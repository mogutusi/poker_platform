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
		case "/user/me":
			w.Header().Set("Content-Type", "text/html")
			w.Header().Set("Set-Cookie", "test=1")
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
	if w := get("/_next/static/a.js"); w.Code != 502 || strings.Contains(w.Body.String(), bad) {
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
