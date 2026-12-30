package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

var sampleManifestTime = time.Date(2026, 12, 29, 10, 15, 0, 0, time.UTC)

func sampleManifestEntry(p, kind, content string) Entry {
	sum := sha256.Sum256([]byte(content))
	return Entry{Path: p, Type: kind, Size: int64(len(content)), SHA256: hex.EncodeToString(sum[:])}
}

func sampleManifest() Manifest {
	return Manifest{
		Version:   1,
		Build:     "v1.0-abc_x",
		IssuedAt:  sampleManifestTime,
		ExpiresAt: sampleManifestTime.Add(7 * 24 * time.Hour),
		Entries: []Entry{
			sampleManifestEntry("/", "html", "<html></html>"),
			sampleManifestEntry("/", "rsc", "1:hello"),
			sampleManifestEntry("/_next/static/chunks/(cards)/[...slug]/表情 + image.webp", "asset", "image"),
		},
	}
}

func sampleManifestJSON(t *testing.T, m Manifest) string {
	t.Helper()
	var wire any = m
	if m.Version == 2 {
		wire = struct {
			Manifest
			ExpiresAt *time.Time `json:"expires_at,omitempty"`
		}{Manifest: m}
	}
	b, err := json.Marshal(wire)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestManifestV2UsesIssuanceAsMetadata(t *testing.T) {
	m := sampleManifest()
	m.Version = 2
	raw := sampleManifestJSON(t, m)
	for _, now := range []time.Time{m.IssuedAt.AddDate(-10, 0, 0), m.IssuedAt, m.IssuedAt.AddDate(10, 0, 0)} {
		got, err := parseManifest([]byte(raw), now)
		if err != nil || got.Version != 2 || got.Build != m.Build || !got.IssuedAt.Equal(m.IssuedAt) ||
			!got.ExpiresAt.IsZero() || len(got.Entries) != len(m.Entries) {
			t.Fatalf("v2 at %s: %+v %v", now, got, err)
		}
	}
	for name, invalid := range map[string]string{
		"missing v1 expiry": strings.Replace(raw, `"version":2`, `"version":1`, 1),
		"unknown version":   strings.Replace(raw, `"version":2`, `"version":3`, 1),
		"v2 null expiry":    strings.Replace(raw, "{", `{"expires_at":null,`, 1),
		"duplicate version": strings.Replace(raw, "{", `{"version":2,`, 1),
		"invalid issuance":  strings.Replace(raw, "10:15:00Z", "88:15:00Z", 1),
		"missing issuance":  strings.Replace(raw, `"issued_at":"2026-12-29T10:15:00Z",`, "", 1),
		"duplicate field":   strings.Replace(raw, `"path":`, `"path":"/","path":`, 1),
		"trailing data":     raw + "[]",
	} {
		if got, err := parseManifest([]byte(invalid), sampleManifestTime); err == nil || got != nil {
			t.Errorf("accepted %s", name)
		}
	}
}

func TestManifestLocalAndClock(t *testing.T) {
	m := sampleManifest()
	name := filepath.Join(t.TempDir(), "本地 清单.json")
	if err := os.WriteFile(name, []byte(sampleManifestJSON(t, m)), 0600); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	got, err := loadManifest(ctx, name, m.IssuedAt)
	if err != nil || got.Build != m.Build || len(got.Entries) != 3 || got.Entries[2] != m.Entries[2] ||
		!got.IssuedAt.Equal(m.IssuedAt) || !got.ExpiresAt.Equal(m.ExpiresAt) {
		t.Fatalf("%+v %v", got, err)
	}
	for _, now := range []time.Time{m.IssuedAt.Add(-1), m.ExpiresAt, m.ExpiresAt.Add(time.Hour)} {
		if got, err := loadManifest(ctx, name, now); err == nil || got != nil {
			t.Fatalf("accepted at %s", now)
		}
	}
	if err := os.Truncate(name, maxManifestBytes+1); err != nil {
		t.Fatal(err)
	}
	for _, source := range []string{name, filepath.Dir(name), name + ".missing"} {
		if got, err := loadManifest(ctx, source, m.IssuedAt); err == nil || got != nil {
			t.Fatal("invalid local source accepted")
		}
	}
	cancelled, cancel := context.WithCancel(ctx)
	cancel()
	if got, err := loadManifest(cancelled, name, m.IssuedAt); got != nil || err == nil {
		t.Fatal("cancelled load accepted")
	}
}

func TestManifestStrictJSON(t *testing.T) {
	m := sampleManifest()
	raw := sampleManifestJSON(t, m)
	mod := func(a, b string) string { return strings.Replace(raw, a, b, 1) }
	for name, data := range map[string]string{
		"trailing":             raw + raw,
		"non-object":           "[]",
		"bad utf8":             mod("abc", "\xff"),
		"duplicate":            mod("\"version\":1", "\"version\":2,\"version\":1"),
		"wrong case":           mod("\"version\"", "\"Version\""),
		"unknown":              mod("{", "{\"unknown\":1,"),
		"bad version":          mod("\"version\":1", "\"version\":2"),
		"null":                 mod("\"html\"", "null"),
		"bad build":            mod(m.Build, "../other"),
		"missing":              mod("\"path\":\"/\",", ""),
		"duplicate path field": mod("\"path\":", "\"p\\u0061th\":\"/\",\"path\":"),
		"fractional size":      mod("\"size\":13", "\"size\":13.0"),
		"huge size":            mod("\"size\":13", "\"size\":18446744073709551615"),
		"off UTC":              mod("10:15:00Z", "11:15:00+01:00"),
		"incomplete time":      mod("10:15:00Z", "10:15:00"),
		"unsafe digest":        mod(m.Entries[0].SHA256, strings.ToUpper(m.Entries[0].SHA256)),
	} {
		t.Run(name, func(t *testing.T) {
			if got, err := parseManifest([]byte(data), sampleManifestTime); err == nil || got != nil {
				t.Fatal("accepted malformed document")
			}
		})
	}
}

func TestManifestConsistency(t *testing.T) {
	cases := map[string]func(*Manifest){
		"missing home":   func(m *Manifest) { m.Entries = m.Entries[1:] },
		"empty":          func(m *Manifest) { m.Entries = nil },
		"duplicate":      func(m *Manifest) { m.Entries = append(m.Entries, m.Entries[0]) },
		"orphan rsc":     func(m *Manifest) { m.Entries[1].Path = "/lobby" },
		"negative":       func(m *Manifest) { m.Entries[0].Size = -1 },
		"zero":           func(m *Manifest) { m.Entries[0].Size = 0 },
		"lifetime":       func(m *Manifest) { m.ExpiresAt = m.IssuedAt.Add(maxManifestLifetime + 1) },
		"empty validity": func(m *Manifest) { m.ExpiresAt = m.IssuedAt },
		"total":          func(m *Manifest) { m.Entries[0].Size = maxManifestTotal },
		"count": func(m *Manifest) {
			for i := 0; i < maxManifestEntries; i++ {
				m.Entries = append(m.Entries, sampleManifestEntry(fmt.Sprintf("/icons/%d.png", i), "asset", "a"))
			}
		},
	}
	for name, modify := range cases {
		t.Run(name, func(t *testing.T) {
			m := sampleManifest()
			modify(&m)
			if got, err := parseManifest([]byte(sampleManifestJSON(t, m)), sampleManifestTime); err == nil || got != nil {
				t.Fatal("accepted inconsistent document")
			}
		})
	}
}

func TestManifestPathAndKind(t *testing.T) {
	for _, p := range []string{
		"", "a.png", "//evil/image.png", "https://example.invalid/a.png", "/a//b.png", "/a/./b.png",
		"/a/../b.png", "/%2e%2e/b.png", "/a%2f/b.png", "/a\\b.png", "/foo.png?x=y",
		"/foo.png#t", "/\x00.png", "/\r\n.png", "/a.png/", "/api/x.js", "/user/x.js",
		"/_next/image", "/plain", "/hello.html", "/f.exe", "/asset:stream.png",
	} {
		if validManifestEntry(sampleManifestEntry(p, "asset", "ok")) {
			t.Errorf("invalid resource %q accepted", p)
		}
	}
	for _, e := range []Entry{
		sampleManifestEntry("/", "asset", "ok"),
		sampleManifestEntry("/game.js", "html", "ok"),
		sampleManifestEntry("/main.css", "rsc", "ok"),
		sampleManifestEntry("/asset.png", "image", "ok"),
		sampleManifestEntry("/_next/static/abc", "html", "ok"),
		sampleManifestEntry("/admin/resolve", "html", "ok"),
	} {
		if validManifestEntry(e) {
			t.Errorf("wrong type accepted %s", e.Path)
		}
	}
}

type manifestTransportFunc func(*http.Request) (*http.Response, error)

func (fn manifestTransportFunc) RoundTrip(req *http.Request) (*http.Response, error) { return fn(req) }

func manifestResponse(code int, body string) *http.Response {
	return &http.Response{StatusCode: code, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(body)), ContentLength: -1}
}

func TestManifestRemoteTrust(t *testing.T) {
	raw := sampleManifestJSON(t, sampleManifest())
	calls := 0
	previous := http.DefaultClient
	t.Cleanup(func() { http.DefaultClient = previous })
	var target string
	http.DefaultClient = &http.Client{Transport: manifestTransportFunc(func(req *http.Request) (*http.Response, error) {
		calls++
		if req.Method != "GET" || req.URL.String() != target || req.Header.Get("Accept-Encoding") != "identity" {
			t.Fatal("unexpected request")
		}
		if target == DefaultManifestURL && req.Header.Get("Accept") != "application/vnd.github.raw+json" {
			t.Fatal("expected raw GitHub response")
		}
		return manifestResponse(200, raw), nil
	})}
	const api = "https://api.github.com/repos/mogutusi/poker_platform/contents/integrity/login.json?ref="
	if DefaultManifestURL != api+"develop" {
		t.Fatal("automatic updates must use develop")
	}
	for _, source := range []string{DefaultManifestURL, manifestOrigin + "develop/integrity/login.json", manifestOrigin + strings.Repeat("a", 40) + "/integrity/login.json"} {
		target = source
		if _, err := loadManifest(context.Background(), source, sampleManifestTime); err != nil {
			t.Fatal(err)
		}
	}
	for _, source := range []string{
		strings.Replace(DefaultManifestURL, "https:", "http:", 1), DefaultManifestURL + "?raw", DefaultManifestURL + "#x",
		strings.Replace(DefaultManifestURL, ".com/", ".com.attacker.invalid/", 1),
		strings.Replace(DefaultManifestURL, ".com/", ".com@attacker.invalid/", 1),
		api + "login-verification", manifestOrigin + "login-verification/integrity/login.json",
		manifestOrigin + "other/integrity/login.json", manifestOrigin + "develop/%69ntegrity/login.json",
		manifestOrigin + "develop/../integrity/login.json",
		manifestOrigin + strings.Repeat("a", 39) + "/integrity/login.json",
		"//example.invalid/login.json", "\\\\example.invalid\\file.json", "file:///tmp/file.json",
	} {
		if m, err := loadManifest(context.Background(), source, sampleManifestTime); m != nil || err == nil {
			t.Fatal("untrusted source accepted")
		}
	}
	if calls != 3 {
		t.Fatalf("unexpected download count %d", calls)
	}
	http.DefaultClient = &http.Client{Transport: manifestTransportFunc(func(req *http.Request) (*http.Response, error) {
		calls++
		r := manifestResponse(302, "redirect")
		r.Header.Set("Location", "https://example.invalid/")
		return r, nil
	})}
	if m, err := loadManifest(context.Background(), DefaultManifestURL, sampleManifestTime); m != nil || err == nil || calls != 4 {
		t.Fatal("followed remote redirect")
	}
}

func TestFetchVerifiedRoutesAndIdentity(t *testing.T) {
	base, _ := url.Parse("http://127.0.0.1:3000/")
	for i, e := range sampleManifest().Entries {
		body := []string{"<html></html>", "1:hello", "image"}[i]
		client := &http.Client{Transport: manifestTransportFunc(func(req *http.Request) (*http.Response, error) {
			if req.Method != "GET" || req.URL.Path != e.Path || req.URL.Host != base.Host || req.URL.RawQuery != "" ||
				req.Header.Get("Accept-Encoding") != "identity" || (req.Header.Get("RSC") == "1") != (e.Type == "rsc") {
				t.Fatal("incorrect request")
			}
			return manifestResponse(200, body), nil
		})}
		got, err := fetchVerified(context.Background(), client, base, e)
		if err != nil || string(got) != body {
			t.Fatalf("wrong body %v", err)
		}
		if client.CheckRedirect != nil || base.Path != "/" {
			t.Fatal("mutated shared client or base")
		}
	}
}

func TestFetchVerifiedNeverReturnsUntrustedBytes(t *testing.T) {
	e := sampleManifestEntry("/", "html", "okay")
	base, _ := url.Parse("http://127.0.0.1:3000")
	for _, mode := range []string{"redirect", "status", "encoding", "short", "oversize", "length", "digest", "network"} {
		t.Run(mode, func(t *testing.T) {
			calls := 0
			client := &http.Client{Transport: manifestTransportFunc(func(req *http.Request) (*http.Response, error) {
				calls++
				resp := manifestResponse(200, "EVIL")
				switch mode {
				case "redirect":
					resp.StatusCode = 307
					resp.Header.Set("Location", "https://example.invalid/")
				case "status":
					resp.StatusCode = 500
				case "encoding":
					resp.Header.Set("Content-Encoding", "gzip")
				case "short":
					resp = manifestResponse(200, "EVI")
				case "oversize":
					resp = manifestResponse(200, "EVILTOOLONG")
				case "length":
					resp.ContentLength = 99999999
				case "network":
					return nil, errors.New("EVIL")
				}
				return resp, nil
			})}
			got, err := fetchVerified(context.Background(), client, base, e)
			if got != nil || err == nil || strings.Contains(err.Error(), "EVIL") || calls != 1 {
				t.Fatalf("unsafe failure %v", err)
			}
		})
	}
}

func TestManifestInWorkingTree(t *testing.T) {
	name := filepath.Join("..", "..", "integrity", "login.json")
	data, err := os.ReadFile(name)
	if os.IsNotExist(err) {
		t.Skip("standalone verifier source")
	}
	var wire Manifest
	if err != nil || json.Unmarshal(data, &wire) != nil {
		t.Fatal("invalid working-tree manifest")
	}
	if _, err := loadManifest(context.Background(), name, wire.IssuedAt); err != nil {
		t.Fatal(err)
	}
}
