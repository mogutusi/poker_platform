package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestVerifiedLoginServedOnceAndScriptBlockedBeforeExecution(t *testing.T) {
	var page string
	const script = "verified()"
	const bad = "unwanted()"
	var pages, scripts atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/":
			pages.Add(1)
			fmt.Fprint(w, page)
		case "/_next/static/a.js":
			if scripts.Add(1) == 1 {
				fmt.Fprint(w, bad)
			} else {
				fmt.Fprint(w, script)
			}
		case "/user/me", "/user/login":
			w.Header().Set("Content-Type", "text/html")
			w.Header().Set("Set-Cookie", "test=1")
			w.Header().Set("Content-Security-Policy", "script-src 'unsafe-eval' 'wasm-unsafe-eval'")
			fmt.Fprint(w, "{}")
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()
	base, _ := url.Parse(server.URL)
	makeItem := func(name, kind, body string) Entry {
		return Entry{Path: name, Type: kind, Size: int64(len(body)), SHA256: fmt.Sprintf("%x", sha256.Sum256([]byte(body)))}
	}
	m := &Manifest{Build: "test", ExpiresAt: time.Now().Add(time.Hour), Entries: []Entry{makeItem("/_next/static/a.js", "asset", script)}}
	page = `<head><meta name="poker-resources-sha256" content="` + resourcesDigest(m) + `"></head><script src='/_next/static/a.js'></script>`
	m.Entries = append(m.Entries, makeItem("/", "html", page))
	initial, err := download(context.Background(), base, m, true)
	if err != nil || pages.Load() != 1 || scripts.Load() != 0 {
		t.Fatalf("startup %v", err)
	}
	h := localApp("127.0.0.1:19691", base, initial, m)
	get := func(path string) *httptest.ResponseRecorder {
		r := httptest.NewRequest("GET", path, nil)
		r.Host = "127.0.0.1:19691"
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}
	if get("/").Body.String() != page || pages.Load() != 1 {
		t.Fatal("page was fetched again")
	}
	if w := get("/_next/static/a.js"); w.Code != 502 || strings.Contains(w.Body.String(), bad) ||
		strings.Contains(w.Header().Get("Content-Security-Policy"), "wasm-unsafe-eval") {
		t.Fatal("unverified script")
	}
	if get("/_next/static/a.js").Body.String() != script || get("/_next/static/a.js").Body.String() != script || scripts.Load() != 2 {
		t.Fatal("invalid cache")
	}
	if get("/off-manifest.js").Code != 404 {
		t.Fatal("allowed unknown script")
	}
	if get("/_next/image?url=https://invalid.example/a.png").Code != 404 {
		t.Fatal("allowed external image")
	}
	if get("/user/daily-code").Code != http.StatusNotFound {
		t.Fatal("retired login notice was forwarded")
	}
	w := httptest.NewRecorder()
	r := httptest.NewRequest(http.MethodPost, "/user/me", strings.NewReader("{}"))
	r.Host = "127.0.0.1:19691"
	r.Header.Set("Origin", "http://"+r.Host)
	h.ServeHTTP(w, r)
	if w.Code != http.StatusOK || w.Header().Get("Content-Type") != "application/json" || w.Header().Get("Set-Cookie") != "" {
		t.Fatal("did not strip response headers")
	}
	if csp := w.Header().Values("Content-Security-Policy"); len(csp) != 1 || csp[0] != "default-src 'none'; sandbox" {
		t.Fatalf("unexpected proxy CSP %q", csp)
	}
	m.ExpiresAt = time.Now().Add(-time.Second)
	h = localApp("127.0.0.1:19691", base, initial, m)
	for _, test := range []struct{ host, origin, endpoint string }{
		{"127.0.0.1:19691", "https://wrong.example", "/user/me"},
		{"external.example", "http://127.0.0.1:19691", "/user/me"},
		{"127.0.0.1:19691", "http://127.0.0.1:19691", "/user/login"},
	} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", test.endpoint, io.NopCloser(strings.NewReader("{}")))
		r.Host = test.host
		r.Header.Set("Origin", test.origin)
		h.ServeHTTP(w, r)
		if w.Code != 403 {
			t.Fatalf("origin/expiry status %d", w.Code)
		}
	}
	// v2 清单没有截止时间，启动时已核对版本。保持窗口打开后仍能正常重新登录。
	m.Version, m.ExpiresAt = 2, time.Time{}
	h = localApp("127.0.0.1:19691", base, initial, m)
	r = httptest.NewRequest("POST", "/user/login", strings.NewReader("{}"))
	r.Host = "127.0.0.1:19691"
	r.Header.Set("Origin", "http://"+r.Host)
	w = httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != http.StatusOK || w.Body.String() != "{}" {
		t.Fatalf("v2 login was not forwarded: %d", w.Code)
	}
}

func TestOnlyVerifiedScriptsAllowWorkerWasm(t *testing.T) {
	const host = "127.0.0.1:19691"
	base, _ := url.Parse("http://localhost")
	cache := make(snapshot)
	m := &Manifest{}
	for _, key := range []fileKey{
		{"/", "html"}, {"/", "rsc"}, {"/app.css", "asset"},
		{"/worker.js", "asset"}, {"/worker.mjs", "asset"},
	} {
		m.Entries = append(m.Entries, Entry{Path: key.path, Type: key.kind})
		cache[key] = []byte("verified")
	}
	h := localApp(host, base, cache, m)
	for key := range cache {
		r := httptest.NewRequest(http.MethodGet, key.path, nil)
		r.Host = host
		if key.kind == "rsc" {
			r.Header.Set("RSC", "1")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		csp := w.Header().Get("Content-Security-Policy")
		want := "script-src 'self' 'unsafe-inline'"
		if key.path == "/worker.js" || key.path == "/worker.mjs" {
			want += " 'wasm-unsafe-eval'"
		}
		if w.Code != http.StatusOK || !strings.Contains(csp, want+";") || strings.Contains(csp, "'unsafe-eval'") {
			t.Errorf("%v: status %d, CSP %q", key, w.Code, csp)
		}
	}
}

func TestOnlyKnownRankingRoutes(t *testing.T) {
	const origin = "http://127.0.0.1:19691"
	for _, test := range []struct {
		path    string
		allowed bool
	}{
		{"/leaderboard", true}, {"/leaderboard/stats", true}, {"/leaderboard/credits", true},
		{"/leaderboard/stats?user=other", false}, {"/leaderboard/unknown", false},
	} {
		r := httptest.NewRequest(http.MethodPost, test.path, nil)
		r.Header.Set("Origin", origin)
		if allowedRequest(r, origin) != test.allowed {
			t.Errorf("unexpected access for %s", test.path)
		}
	}
}
