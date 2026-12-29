package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"
	"testing/fstest"
	"time"
)

func sampleBundle(t *testing.T, m Manifest, page string) fstest.MapFS {
	t.Helper()
	files := fstest.MapFS{"bundle/login.json": {Data: []byte(sampleManifestJSON(t, m))}}
	for i, body := range []string{page, "1:hello", "image"} {
		files["bundle/"+m.Entries[i].SHA256] = &fstest.MapFile{Data: []byte(body)}
	}
	return files
}

func mockBundleNetwork(t *testing.T, update *Manifest) *int {
	t.Helper()
	client, transport := http.DefaultClient, http.DefaultTransport
	t.Cleanup(func() { http.DefaultClient, http.DefaultTransport = client, transport })
	calls := 0
	blocked := transport.(*http.Transport).Clone()
	blocked.DialContext = func(context.Context, string, string) (net.Conn, error) {
		t.Error("attempted to download a bundled resource")
		return nil, errors.New("offline")
	}
	http.DefaultTransport = blocked
	http.DefaultClient = &http.Client{Transport: manifestTransportFunc(func(r *http.Request) (*http.Response, error) {
		calls++
		if update == nil || r.Method != http.MethodGet || r.URL.String() != DefaultManifestURL {
			t.Errorf("unexpected network request: %s %s", r.Method, r.URL)
			return nil, errors.New("offline")
		}
		return manifestResponse(200, sampleManifestJSON(t, *update)), nil
	})}
	return &calls
}

func TestBundledReleaseServesEveryVariantOffline(t *testing.T) {
	mockBundleNetwork(t, nil)
	m, page := pinnedSample()
	got, cache, err := bundledRelease(context.Background(), sampleBundle(t, m, page), "", true)
	if err != nil || got == nil || got.Build != m.Build || len(cache) != len(m.Entries) {
		t.Fatalf("incomplete bundle: %v", err)
	}
	base := &url.URL{Scheme: "http", Host: "example.invalid"}
	h := localApp("127.0.0.1:19691", base, cache, got)
	for i, body := range []string{page, "1:hello", "image"} {
		e := m.Entries[i]
		r := httptest.NewRequest(http.MethodGet, (&url.URL{Path: e.Path}).String(), nil)
		r.Host = "127.0.0.1:19691"
		if e.Type == "rsc" {
			r.Header.Set("RSC", "1")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != 200 || w.Body.String() != body {
			t.Fatalf("%s %s: status %d, wrong response", e.Type, e.Path, w.Code)
		}
	}
}

func TestBundledReleaseRejectsPartialOrAlteredBundle(t *testing.T) {
	mockBundleNetwork(t, nil)
	for _, name := range []string{"missing", "tampered", "size", "pin"} {
		t.Run(name, func(t *testing.T) {
			m, page := pinnedSample()
			if name == "pin" {
				m.Build += "-changed"
			}
			if name == "size" {
				m.Entries[0].Size++
			}
			files := sampleBundle(t, m, page)
			key := "bundle/" + m.Entries[2].SHA256
			switch name {
			case "missing":
				delete(files, key)
			case "tampered":
				files[key].Data = []byte("Image")
			}
			if _, cache, err := bundledRelease(context.Background(), files, "", true); err == nil || cache != nil {
				t.Fatal("made an invalid bundle available")
			}
		})
	}
}

func TestBundledReleaseRenewalKeepsOneBuild(t *testing.T) {
	m, page := pinnedSample()
	expired := m
	expired.IssuedAt = m.IssuedAt.Add(-24 * time.Hour)
	expired.ExpiresAt = m.IssuedAt
	files := sampleBundle(t, expired, page)
	calls := mockBundleNetwork(t, &m)
	ctx := context.Background()
	if _, cache, err := bundledRelease(ctx, files, "", false); err == nil || cache != nil || *calls != 0 {
		t.Fatal("expired bundle used or renewed without auto")
	}
	got, cache, err := bundledRelease(ctx, files, "", true)
	if err != nil || got == nil || !got.ExpiresAt.Equal(m.ExpiresAt) || len(cache) != len(m.Entries) || *calls != 1 {
		t.Fatalf("failed to renew identical resources: calls=%d err=%v", *calls, err)
	}
	m.Build += "-next"
	next := `<head><meta name="poker-resources-sha256" content="` + resourcesDigest(&m) + `"></head>`
	m.Entries[0] = sampleManifestEntry("/", "html", next)
	if _, cache, err := bundledRelease(ctx, files, "", true); err == nil || cache != nil || *calls != 2 {
		t.Fatal("mixed embedded files with another release")
	}
}
