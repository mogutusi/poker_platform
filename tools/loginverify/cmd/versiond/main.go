// Command versiond answers the launcher's version check without touching game sessions.
package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"

	"poker_platform/tools/loginverify/internal/version"
)

var (
	hex32      = regexp.MustCompile("^[0-9a-f]{64}$")
	buildID    = regexp.MustCompile("^[a-zA-Z0-9_-][a-zA-Z0-9._+-]{0,127}$")
	errRelease = errors.New("invalid release manifest")
	errKey     = errors.New("expected an Ed25519 PKCS8 PEM private key")
)

func readBounded(path string, limit int64) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(data)) > limit {
		return nil, errors.New("cannot read bounded file")
	}
	return data, nil
}

func signingKey(path string) (ed25519.PrivateKey, error) {
	raw, err := readBounded(path, 4096)
	if err != nil {
		return nil, errKey
	}
	defer clear(raw)
	block, rest := pem.Decode(raw)
	if block == nil || block.Type != "PRIVATE KEY" || len(bytes.TrimSpace(rest)) != 0 {
		return nil, errKey
	}
	defer clear(block.Bytes)
	parsed, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	key, ok := parsed.(ed25519.PrivateKey)
	if err != nil || !ok {
		return nil, errKey
	}
	return key, nil
}

// Read through the current release symlink on every request. Both fields come
// from one file descriptor even when a new deployment switches the symlink.
func release(path string) (string, string, error) {
	raw, err := readBounded(path, 2<<20)
	if err != nil {
		return "", "", errRelease
	}
	var m struct {
		Version int
		Build   string
		Entries []struct{ Path, Type, SHA256 string }
	}
	if json.Unmarshal(raw, &m) != nil || (m.Version != 1 && m.Version != 2) ||
		!buildID.MatchString(m.Build) || len(m.Entries) > 4096 {
		return "", "", errRelease
	}
	var digest string
	for _, e := range m.Entries {
		if e.Path == "/" && e.Type == "html" {
			if digest != "" || !hex32.MatchString(e.SHA256) {
				return "", "", errRelease
			}
			digest = e.SHA256
		}
	}
	if digest == "" {
		return "", "", errRelease
	}
	return m.Build, digest, nil
}

func handler(path string, key ed25519.PrivateKey) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		if r.URL.EscapedPath() != "/client/version" {
			http.NotFound(w, r)
			return
		}
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", http.MethodGet)
			http.Error(w, "GET required", http.StatusMethodNotAllowed)
			return
		}
		nonce, ok := strings.CutPrefix(r.URL.RawQuery, "nonce=")
		if !ok || !hex32.MatchString(nonce) || r.ContentLength != 0 || len(r.TransferEncoding) != 0 {
			http.Error(w, "invalid version request", http.StatusBadRequest)
			return
		}
		build, digest, err := release(path)
		if err != nil {
			http.Error(w, "release unavailable", http.StatusServiceUnavailable)
			return
		}
		sig := ed25519.Sign(key, version.Message(nonce, build, digest))
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(version.Reply{
			Nonce: nonce, Build: build, LoginSHA256: digest, Signature: hex.EncodeToString(sig),
		})
	})
}

func loopback(addr string) bool {
	host, port, err := net.SplitHostPort(addr)
	n, parseErr := strconv.ParseUint(port, 10, 16)
	return err == nil && host == "127.0.0.1" && parseErr == nil && n != 0
}

func main() {
	addr := flag.String("listen", "127.0.0.1:18971", "loopback listen address")
	path := flag.String("manifest", "/opt/poker-trial/current/login.json", "published frontend manifest")
	keyPath := flag.String("key", "", "path to the version signing key (Ed25519 PKCS8 PEM)")
	flag.Parse()
	if !loopback(*addr) || *keyPath == "" || flag.NArg() != 0 {
		log.Fatal("require -listen 127.0.0.1:PORT and -key PATH")
	}
	key, err := signingKey(*keyPath)
	if err != nil {
		log.Fatal(err)
	}
	if _, _, err := release(*path); err != nil {
		log.Fatal(err)
	}
	srv := &http.Server{
		Addr: *addr, Handler: handler(*path, key), MaxHeaderBytes: 4096,
		ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 5 * time.Second,
		WriteTimeout: 5 * time.Second, IdleTimeout: 15 * time.Second,
	}
	log.Fatal(srv.ListenAndServe())
}
