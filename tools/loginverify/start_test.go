package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func pinnedSample() (Manifest, string) {
	m := sampleManifest()
	m.IssuedAt = time.Now().UTC().Add(-time.Hour)
	m.ExpiresAt = m.IssuedAt.Add(48 * time.Hour)
	page := `<head><meta name="poker-resources-sha256" content="` + resourcesDigest(&m) + `"></head>`
	m.Entries[0] = sampleManifestEntry("/", "html", page)
	return m, page
}

func TestPinBindsEverythingExceptHomeAndDates(t *testing.T) {
	m, page := pinnedSample()
	m.ExpiresAt = m.ExpiresAt.Add(time.Hour)
	if verifyLoginResources([]byte(page), &m) != nil {
		t.Fatal("valid page rejected")
	}
	for _, body := range []string{"<head></head>", page + page} {
		if verifyLoginResources([]byte(body), &m) == nil {
			t.Fatal("missing or multiple markers")
		}
	}
	for _, change := range []func(*Manifest){
		func(m *Manifest) { m.Build += "x" },
		func(m *Manifest) { m.Entries[1].SHA256 = m.Entries[2].SHA256 },
		func(m *Manifest) { m.Entries[2].Path = "/logo.png" },
		func(m *Manifest) { m.Entries[2].Size++ },
		func(m *Manifest) { m.Entries[1], m.Entries[2] = m.Entries[2], m.Entries[1] },
	} {
		m, _ := pinnedSample()
		change(&m)
		if verifyLoginResources([]byte(page), &m) == nil {
			t.Fatal("accepted changed resource list")
		}
	}
}

func TestAutoUsesTrustedUpdateOnlyWhenNecessary(t *testing.T) {
	m, page := pinnedSample()
	app := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			t.Error("downloaded more than the entry page")
		}
		fmt.Fprint(w, page)
	}))
	defer app.Close()
	base, _ := url.Parse(app.URL)
	file := filepath.Join(t.TempDir(), "login.json")
	write := func(m Manifest) {
		if err := os.WriteFile(file, []byte(sampleManifestJSON(t, m)), 0600); err != nil {
			t.Fatal(err)
		}
	}
	prev := http.DefaultClient
	t.Cleanup(func() { http.DefaultClient = prev })
	calls := 0
	http.DefaultClient = &http.Client{Transport: manifestTransportFunc(func(req *http.Request) (*http.Response, error) {
		if req.URL.String() != DefaultManifestURL {
			t.Fatal("wrong update source")
		}
		calls++
		return manifestResponse(200, sampleManifestJSON(t, m)), nil
	})}
	verify := func(auto, ok bool, n int) {
		_, cache, err := verifyRelease(context.Background(), base, file, auto, true)
		if (err == nil) != ok || (cache != nil) != ok || calls != n {
			t.Fatalf("success=%v calls=%d err=%v", ok, calls, err)
		}
	}
	write(m)
	verify(true, true, 0)
	expired, _ := pinnedSample()
	expired.IssuedAt = m.IssuedAt.Add(-2 * time.Hour)
	expired.ExpiresAt = m.IssuedAt
	write(expired)
	verify(false, false, 0)
	verify(true, true, 1)
	old, _ := pinnedSample()
	old.IssuedAt = m.IssuedAt.Add(-time.Hour)
	old.Entries[0].Size++
	write(old)
	verify(true, true, 2)
	old.IssuedAt = m.IssuedAt.Add(time.Minute)
	write(old)
	verify(true, false, 3)
	changed, _ := pinnedSample()
	changed.Entries[1].Size++
	write(changed)
	verify(true, false, 3)
}

func TestSavedSiteNeverAcceptsCredentialsOrPaths(t *testing.T) {
	file := filepath.Join(t.TempDir(), "config", "site.txt")
	addr, err := site("https://example.org:18443/")
	if err != nil || saveSite(file, addr) != nil || savedSite(file) != "https://example.org:18443" {
		t.Fatal("site save/load")
	}
	for _, bad := range []string{"http://name:password@example.org", "https://example.org/?sid=1", "https://example.org/a"} {
		if err := os.WriteFile(file, []byte(bad), 0600); err != nil || savedSite(file) != "" {
			t.Fatal("unsafe site accepted")
		}
	}
}
