package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func TestPostBoundToSession(t *testing.T) {
	var calls atomic.Int32
	sid := "0123456789012345678901"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		var msg map[string]string
		if r.Method != "POST" || r.URL.Path != "/user/me" || json.NewDecoder(r.Body).Decode(&msg) != nil || msg["sid"] != sid || len(msg) != 2 {
			t.Error("unexpected outbound request")
		}
		w.WriteHeader(401)
	}))
	defer server.Close()
	c := &Client{remote: newTransport(server.URL, nil)}
	body := fmt.Sprintf(`{"sid":"%s","frame":"%s","extra":"forbidden"}`, sid, strings.Repeat("aa", 64))
	if c.Post("/user/me", body).Status != 403 {
		t.Fatal("no session")
	}
	c.remote.bind(sid)
	for _, path := range []string{"/user/login", "/user/me?x=y", "/client/bootstrap/v1/open", "/client/bootstrap/v1/login", "//other.host/user/me"} {
		if c.Post(path, body).Status != 403 {
			t.Fatal(path)
		}
	}
	if c.Post("/user/me", strings.Replace(body, sid, "other", 1)).Status != 403 || c.Post("/user/me", body).Status != 401 || calls.Load() != 1 {
		t.Fatal("incorrect forwarding")
	}
}

func TestPageBoundaries(t *testing.T) {
	ui, err := loadUI(seed)
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/", "/lobby", "/game"} {
		w := httptest.NewRecorder()
		ui.ServeHTTP(w, httptest.NewRequest("GET", path, nil))
		if w.Code != 200 || strings.Contains(w.Body.String(), `id="kuser"`) || !strings.Contains(w.Header().Get("Content-Security-Policy"), "frame-src 'none'") {
			t.Fatalf("unexpected page %s", path)
		}
	}
	for _, path := range []string{"/_verify.js", "/client/bootstrap/v1/open", "/user/login", "/bundle/login.json", "/vault.bin"} {
		w := httptest.NewRecorder()
		ui.ServeHTTP(w, httptest.NewRequest("GET", path, nil))
		if w.Code != 404 {
			t.Fatal(path)
		}
	}
}
