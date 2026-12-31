package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io/fs"
	"net/http"
	"path"
	"strings"
	"time"
)

type route struct{ path, kind string }
type desktopUI struct {
	build string
	files map[route][]byte
}

// Keep MIME deterministic, even when the host has no system MIME database.
var contentTypes = map[string]string{
	".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
	".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".avif": "image/avif",
	".woff2": "font/woff2", ".mp3": "audio/mpeg",
}

func loadUI(files fs.FS) (*desktopUI, error) {
	raw, err := fs.ReadFile(files, "bundle/login.json")
	if err != nil {
		return nil, fmt.Errorf("run python3 stage.py before building: %w", err)
	}
	var manifest struct {
		Version int
		Build   string
		Entries []struct {
			Path, Type, SHA256 string
			Size               int
		}
	}
	if err := json.Unmarshal(raw, &manifest); err != nil || manifest.Version != 2 || manifest.Build == "" {
		return nil, fmt.Errorf("invalid embedded manifest")
	}
	ui := &desktopUI{manifest.Build, make(map[route][]byte)}
	for _, e := range manifest.Entries {
		k := route{e.Path, e.Type}
		if !strings.HasPrefix(e.Path, "/") || path.Clean(e.Path) != e.Path || ui.files[k] != nil ||
			(e.Type != "html" && e.Type != "rsc" && !(e.Type == "asset" && contentTypes[path.Ext(e.Path)] != "")) {
			return nil, fmt.Errorf("invalid route %v", k)
		}
		data, err := fs.ReadFile(files, "bundle/"+e.SHA256)
		digest := sha256.Sum256(data)
		if err != nil || len(data) != e.Size || hex.EncodeToString(digest[:]) != e.SHA256 {
			return nil, fmt.Errorf("asset check failed: %v", k)
		}
		ui.files[k] = data
	}
	if ui.files[route{"/", "html"}] == nil {
		return nil, fmt.Errorf("missing login page")
	}
	for k, data := range ui.files {
		if k.kind != "html" {
			continue
		}
		if ui.files[route{k.path, "rsc"}] == nil || !bytes.Contains(data, []byte("</head>")) {
			return nil, fmt.Errorf("incomplete Next page: %s", k.path)
		}
	}
	return ui, nil
}

func (ui *desktopUI) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		http.Error(w, "desktop", http.StatusMethodNotAllowed)
		return
	}
	name := r.URL.Path
	if name == "/index.html" {
		name = "/"
	}
	if name == "/_next/image" {
		name = r.URL.Query().Get("url")
		if !strings.HasPrefix(contentTypes[path.Ext(name)], "image/") {
			http.NotFound(w, r)
			return
		}
	}
	k := route{name, "asset"}
	typ := contentTypes[path.Ext(name)]
	if ui.files[route{name, "html"}] != nil {
		w.Header().Set("Vary", "RSC")
		// Android's WebView bridge transports RSC as a query parameter.
		if r.Header.Get("RSC") == "1" || r.URL.Query().Get("_poker_rsc") == "1" {
			k.kind, typ = "rsc", "text/x-component"
		} else {
			k.kind, typ = "html", "text/html; charset=utf-8"
		}
	}
	data := ui.files[k]
	if data == nil {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Type", typ)
	w.Header().Set("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; "+
		"connect-src 'self'; worker-src 'self'; object-src 'none'; frame-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
	http.ServeContent(w, r, name, time.Time{}, bytes.NewReader(data))
}
