package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"poker_platform/tools/loginverify/internal/version"
)

func TestSignedVersionCheck(t *testing.T) {
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	m, _ := pinnedSample()
	m.Version = 2
	sign := func(nonce, build, digest string) version.Reply {
		message := version.Message(nonce, build, digest)
		return version.Reply{Nonce: nonce, Build: build, LoginSHA256: digest, Signature: hex.EncodeToString(ed25519.Sign(priv, message))}
	}
	nonce := strings.Repeat("ab", 32)
	digest := m.Entries[0].SHA256
	valid := sign(nonce, m.Build, digest)
	bad := valid
	bad.Build += "-changed"
	for _, tt := range []struct {
		name  string
		reply version.Reply
		want  error
	}{
		{"current", valid, nil},
		{"different request", sign(strings.Repeat("cd", 32), m.Build, digest), errVersionSignature},
		{"invalid signature", bad, errVersionSignature},
		{"new build", sign(nonce, "next", digest), errVersionMismatch},
		{"new content", sign(nonce, m.Build, strings.Repeat("ab", 32)), errVersionMismatch},
	} {
		t.Run(tt.name, func(t *testing.T) {
			raw, _ := json.Marshal(tt.reply)
			if err := verifyVersionReply(raw, nonce, &m, pub); !errors.Is(err, tt.want) {
				t.Fatalf("got %v, want %v", err, tt.want)
			}
		})
	}
	raw, _ := json.Marshal(valid)
	for _, invalid := range []string{string(raw) + "{}", string(raw[:len(raw)-1]) + `,"nonce":"` + nonce + `"}`, "{}"} {
		if !errors.Is(verifyVersionReply([]byte(invalid), nonce, &m, pub), errVersionSignature) {
			t.Fatal("unexpected response accepted")
		}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fresh := r.URL.Query().Get("nonce")
		if r.Method != "GET" || r.URL.Path != "/client/version" || !manifestDigest.MatchString(fresh) || len(r.URL.Query()) != 1 {
			t.Error("expected only a 32-byte nonce in the version query")
			http.Error(w, "bad request", 400)
			return
		}
		_ = json.NewEncoder(w).Encode(sign(fresh, m.Build, digest))
	}))
	defer server.Close()
	base, _ := url.Parse(server.URL)
	if err := checkFrontendVersion(context.Background(), base, &m, pub); err != nil {
		t.Fatal(err)
	}
	if err := checkFrontendVersion(context.Background(), base, &m, nil); !errors.Is(err, errVersionSignature) {
		t.Fatal("expected key validation")
	}
}

func TestVersionRequestFailsClosed(t *testing.T) {
	m, _ := pinnedSample()
	for _, code := range []int{200, 302, 503} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/client/version" {
				t.Error("followed redirect")
			}
			w.Header().Set("Location", "/other")
			w.WriteHeader(code)
			_, _ = w.Write([]byte(strings.Repeat("a", 2049)))
		}))
		base, _ := url.Parse(server.URL)
		err := checkFrontendVersion(context.Background(), base, &m, nil)
		server.Close()
		if err == nil || errors.Is(err, errVersionMismatch) || errors.Is(err, errVersionSignature) {
			t.Fatalf("invalid transport error: %v", err)
		}
	}
}
