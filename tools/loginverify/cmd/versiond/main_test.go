package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"poker_platform/tools/loginverify/internal/version"
)

func put(t *testing.T, path, data string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestPublishedVersion(t *testing.T) {
	public, private, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(private)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	keyPath := filepath.Join(dir, "key.pem")
	put(t, keyPath, string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})))
	key, err := signingKey(keyPath)
	if err != nil || !key.Equal(private) {
		t.Fatal("failed to load test key")
	}
	current := filepath.Join(dir, "current")
	h := handler(filepath.Join(current, "login.json"), key)
	for v := 1; v <= 2; v++ {
		build := fmt.Sprintf("build-%d", v)
		next := filepath.Join(dir, build)
		if err := os.Mkdir(next, 0700); err != nil {
			t.Fatal(err)
		}
		digest := strings.Repeat(fmt.Sprint(v), 64)
		meta := ""
		if v == 1 {
			meta = `"expires_at":"2001-01-01T00:00:00Z",`
		}
		put(t, filepath.Join(next, "login.json"), fmt.Sprintf(
			`{"version":%d,%s"build":"%s","entries":[{"path":"/","type":"rsc"},{"path":"/","type":"html","sha256":"%s"}]}`,
			v, meta, build, digest))
		if err := os.Symlink(next, current+".new"); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(current+".new", current); err != nil {
			t.Fatal(err)
		}
		nonce := strings.Repeat("ab", 32)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest("GET", "/client/version?nonce="+nonce, nil))
		if w.Code != 200 || w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("Content-Type") != "application/json" {
			t.Fatal("unexpected headers or status", w.Code, w.Header())
		}
		var reply version.Reply
		if json.Unmarshal(w.Body.Bytes(), &reply) != nil || reply.Build != build || reply.LoginSHA256 != digest || reply.Nonce != nonce {
			t.Fatal("wrong release or nonce")
		}
		message := []byte("poker-frontend-version-v1\n" + nonce + "\n" + build + "\n" + digest + "\n")
		sig, err := hex.DecodeString(reply.Signature)
		if err != nil || !ed25519.Verify(public, message, sig) {
			t.Fatal("unexpected signature")
		}
	}
}

func TestRejectInvalidChecks(t *testing.T) {
	nonce := strings.Repeat("e", 64)
	path := "/client/version?nonce=" + nonce
	h := handler(filepath.Join(t.TempDir(), "missing"), nil)
	for _, tc := range []struct {
		method, target, body string
		status               int
	}{
		{"POST", path, "", 405},
		{"GET", "/other", "", 404},
		{"GET", "/client/version", "", 400},
		{"GET", path + "&other=1", "", 400},
		{"GET", path + "&nonce=" + nonce, "", 400},
		{"GET", path[:len(path)-1], "", 400},
		{"GET", "/client/version?nonce=" + strings.ToUpper(nonce), "", 400},
		{"GET", path, "unexpected", 400},
		{"GET", path, "", 503},
	} {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest(tc.method, tc.target, strings.NewReader(tc.body)))
		if w.Code != tc.status || w.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("%s %s: status %d, want %d", tc.method, tc.target, w.Code, tc.status)
		}
	}
}

func TestInvalidFiles(t *testing.T) {
	path := filepath.Join(t.TempDir(), "test")
	digest := strings.Repeat("d", 64)
	login := `{"path":"/","type":"html","sha256":"` + digest + `"}`
	valid := `{"version":2,"build":"web","entries":[` + login + `]}`
	for _, data := range []string{
		"invalid", strings.Replace(valid, "2,", "3,", 1),
		strings.Replace(valid, "web", "bad build", 1),
		strings.Replace(valid, digest, strings.ToUpper(digest), 1),
		strings.Replace(valid, login, login+","+login, 1),
		strings.Replace(valid, login, "", 1),
		valid + strings.Repeat(" ", 2<<20),
	} {
		put(t, path, data)
		if _, _, err := release(path); err == nil {
			t.Error("accepted invalid release")
		}
	}
	put(t, path, "invalid key")
	if _, err := signingKey(path); err == nil {
		t.Fatal("invalid key accepted")
	}
}

func TestLoopbackOnly(t *testing.T) {
	if !loopback("127.0.0.1:18971") {
		t.Fatal("expected loopback")
	}
	for _, addr := range []string{"0.0.0.0:8000", ":8000", "localhost:123", "127.0.0.1:0", "127.0.0.1:65536"} {
		if loopback(addr) {
			t.Error("unexpected listen address", addr)
		}
	}
}
