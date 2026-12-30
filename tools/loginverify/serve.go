package main

import (
	"bytes"
	"fmt"
	"net/http"
	"net/http/httputil"
	"net/url"
	"path"
	"strings"
	"sync"
	"time"
)

const scriptType = "text/javascript; charset=utf-8"

// 每个清单项独立排队，允许不同资源并行。同一资源只有哈希匹配的内容才进入内存。
type verifiedFile struct {
	mu    sync.Mutex
	entry Entry
	bytes []byte
}

func (f *verifiedFile) load(r *http.Request, client *http.Client, upstream *url.URL) ([]byte, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.bytes != nil {
		return f.bytes, nil
	}
	data, err := fetchVerified(r.Context(), client, upstream, f.entry)
	if err != nil {
		return nil, err
	}
	f.bytes = data
	return data, nil
}

func localApp(host string, upstream *url.URL, cache snapshot, manifest *Manifest) http.Handler {
	files := make(map[fileKey]*verifiedFile, len(manifest.Entries))
	for _, e := range manifest.Entries {
		key := fileKey{e.Path, e.Type}
		files[key] = &verifiedFile{entry: e, bytes: cache[key]}
	}
	client := &http.Client{Timeout: 30 * time.Second}
	until := manifest.ExpiresAt
	proxy := backend(upstream)
	localOrigin := "http://" + host
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != host || r.URL.IsAbs() || r.URL.RawPath != "" || r.URL.Path != path.Clean(r.URL.Path) ||
			(r.Header.Get("Origin") != "" && r.Header.Get("Origin") != localOrigin) {
			http.Error(w, "invalid local origin", http.StatusForbidden)
			return
		}
		name := r.URL.Path
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("Cache-Control", "no-store")
		// 服务器的输入永远不能成为本机源的可执行脚本、HTML、重定向或 Cookie。
		if r.Method == "POST" || name == "/ws" {
			if !allowedRequest(r, localOrigin) {
				http.Error(w, "request not allowed", http.StatusForbidden)
				return
			}
			if name == "/user/login" && !until.IsZero() && !time.Now().Before(until) {
				http.Error(w, "verification expired, restart the launcher", http.StatusForbidden)
				return
			}
			w.Header().Set("Content-Security-Policy", "default-src 'none'; sandbox")
			proxy.ServeHTTP(w, r)
			return
		}
		if r.Method != "GET" && r.Method != "HEAD" {
			http.NotFound(w, r)
			return
		}
		// Next 图片优化地址仅映射到对应的已验证原图，拒绝任意 URL。
		if name == "/_next/image" {
			name = r.URL.Query().Get("url")
			if !strings.HasPrefix(assetType(name), "image/") {
				http.NotFound(w, r)
				return
			}
		}
		kind, typ := "asset", assetType(name)
		if _, ok := files[fileKey{name, "html"}]; ok {
			if r.Header.Get("RSC") == "1" {
				kind, typ = "rsc", "text/x-component"
			} else {
				kind, typ = "html", "text/html; charset=utf-8"
			}
			w.Header().Set("Vary", "RSC")
		}
		file, ok := files[fileKey{name, kind}]
		if !ok || typ == "" {
			http.NotFound(w, r)
			return
		}
		data, err := file.load(r, client, upstream)
		if err != nil {
			if r.Context().Err() == nil {
				fmt.Printf("拒绝未核验的文件 %s。%v\n", file.entry.Path, err)
			}
			http.Error(w, "resource verification failed", http.StatusBadGateway)
			return
		}
		// Next 的内联启动脚本也是已哈希 HTML 的一部分。只允许当前本机源通信。
		scriptSrc := "'self' 'unsafe-inline'"
		if typ == scriptType {
			// 独立 Worker 使用脚本响应的 CSP。仅已核验的脚本允许编译 Argon2id 的 WASM。
			scriptSrc += " 'wasm-unsafe-eval'"
		}
		w.Header().Set("Content-Security-Policy", fmt.Sprintf("default-src 'self'; script-src %s; style-src 'self' 'unsafe-inline'; connect-src 'self' ws://%s; img-src 'self' blob: data:; media-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'", scriptSrc, host))
		w.Header().Set("Content-Type", typ)
		http.ServeContent(w, r, name, time.Time{}, bytes.NewReader(data))
	})
}

func assetType(name string) string {
	switch strings.ToLower(path.Ext(name)) {
	case ".js", ".mjs":
		return scriptType
	case ".css":
		return "text/css; charset=utf-8"
	case ".png":
		return "image/png"
	case ".webp":
		return "image/webp"
	case ".avif":
		return "image/avif"
	case ".jpeg", ".jpg":
		return "image/jpeg"
	case ".ico":
		return "image/x-icon"
	case ".gif":
		return "image/gif"
	case ".woff2":
		return "font/woff2"
	case ".woff":
		return "font/woff"
	case ".ttf":
		return "font/ttf"
	case ".mp3":
		return "audio/mpeg"
	case ".wav":
		return "audio/wav"
	case ".ogg":
		return "audio/ogg"
	}
	return ""
}

func allowedRequest(r *http.Request, origin string) bool {
	name := r.URL.Path
	if r.Header.Get("Origin") != origin {
		return false
	}
	if name == "/ws" {
		return r.Method == "GET" && strings.EqualFold(r.Header.Get("Upgrade"), "websocket") && r.URL.Query().Get("sid") != ""
	}
	if r.Method != "POST" || r.Header.Get("Upgrade") != "" || r.URL.RawQuery != "" {
		return false
	}
	switch name {
	case "/user/login", "/user/logout", "/user/renew", "/user/me", "/user/nickname", "/user/password",
		"/media/library", "/media/upload", "/media/clear-avatar", "/media/delete", "/media/read", "/media/favorite",
		"/lobby/rooms", "/hands", "/leaderboard", "/leaderboard/stats", "/leaderboard/credits", "/stats/me",
		"/admin/requests", "/admin/grants", "/admin/grant", "/admin/resolve", "/admin/players", "/admin/withdrawals", "/admin/withdrawal",
		"/chips/mine", "/chips/request", "/chips/cancel", "/chips/wallet", "/chips/withdraw", "/chips/confirm":
		return true
	}
	return false
}

func backend(base *url.URL) *httputil.ReverseProxy {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.ResponseHeaderTimeout = 20 * time.Second
	return &httputil.ReverseProxy{
		Transport: transport,
		Rewrite: func(p *httputil.ProxyRequest) {
			p.SetURL(base)
			h := make(http.Header)
			if p.In.URL.Path == "/ws" {
				for _, key := range []string{"Upgrade", "Connection", "Sec-WebSocket-Key", "Sec-WebSocket-Version"} {
					h.Set(key, p.In.Header.Get(key))
				}
			} else if p.In.Method == "POST" {
				h.Set("Content-Type", "application/json")
			}
			h.Set("Origin", base.Scheme+"://"+base.Host)
			p.Out.Header = h
		},
		ModifyResponse: func(r *http.Response) error {
			h := make(http.Header)
			if r.StatusCode == 101 && r.Request.URL.Path == "/ws" {
				for _, key := range []string{"Upgrade", "Connection", "Sec-WebSocket-Accept"} {
					h.Set(key, r.Header.Get(key))
				}
			} else {
				if r.StatusCode < 200 || (r.StatusCode >= 300 && r.StatusCode < 400) {
					return fmt.Errorf("unexpected response")
				}
				h.Set("Content-Type", "application/json")
				if delay := r.Header.Get("Retry-After"); delay != "" {
					h.Set("Retry-After", delay)
				}
			}
			r.Header = h
			r.Trailer = nil
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			http.Error(w, "upstream unavailable", http.StatusBadGateway)
		},
	}
}
