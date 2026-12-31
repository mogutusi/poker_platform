package release

import (
	"archive/zip"
	"bytes"
	"crypto/elliptic"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"testing/fstest"

	"github.com/emmansun/gmsm/sm2"
)

func TestAndroidCatalogInstall(t *testing.T) {
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for _, name := range []string{"AndroidManifest.xml", "classes.dex", "lib/arm64-v8a/libwails.so"} {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = w.Write([]byte(name)); err != nil {
			t.Fatal(err)
		}
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	const platform = "android-arm64"
	if checkProgram("android-amd64", b.Bytes()) == nil || checkProgram("darwin-arm64", b.Bytes()) == nil || checkProgram(target, b.Bytes()) == nil {
		t.Fatal("accepted wrong binary")
	}
	key, err := sm2.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	apk := filepath.Join(dir, "app.apk")
	put(t, apk, b.Bytes())
	out := filepath.Join(dir, "release")
	ui := bundle(t, "android")
	if err := PublishTarget(key, platform, 2, 2, ui, apk, out); err != nil {
		t.Fatal(err)
	}
	raw := file(t, filepath.Join(out, "metadata.json"))
	catalog, _ := json.Marshal(map[string]any{"platforms": map[string]json.RawMessage{platform: raw, "darwin-arm64": raw}})
	client := &Client{Dir: t.TempDir(), Seed: fstest.MapFS{}, PublicKey: hex.EncodeToString(elliptic.MarshalCompressed(key.Curve, key.X, key.Y)), SeedSeq: 1, ExeVersion: 1}
	count := serve(t, client, filepath.Join(out, "public"))
	for _, wrong := range []string{target, "darwin-arm64", "android-amd64", "unknown"} {
		client.Target = wrong
		if _, _, err = client.Apply(t.Context(), catalog); err == nil || count.Load() != 0 {
			t.Fatal("platform mismatch accepted", wrong)
		}
	}
	client.Target = platform
	var calls int
	var path string
	client.Installer = func(p string) error { calls++; path = p; return nil }
	if client.Install() == nil {
		t.Fatal("install without a trial")
	}
	if _, _, err = client.Apply(t.Context(), catalog); !errors.Is(err, ErrRestart) || calls != 0 {
		t.Fatal("unexpected handoff", err)
	}
	for range 2 {
		if err = client.Install(); err != nil {
			t.Fatal(err)
		}
	}
	if calls != 2 || filepath.Ext(path) != ".apk" || !bytes.Equal(file(t, path), b.Bytes()) {
		t.Fatal("wrong installer dispatch")
	}
	if a, _ := client.receipt(); a != nil {
		t.Fatal("installed before OS confirmation")
	}
	put(t, path, []byte("changed"))
	if client.Install() == nil || calls != 2 {
		t.Fatal("tampered APK reached installer")
	}
	// A replacement by Android starts directly from the new APK.
	client.PackagePath = apk
	client.ExeVersion = 2
	client.SeedSeq = 2
	client.Seed = os.DirFS(dir)
	if err = os.Rename(ui, filepath.Join(dir, "bundle")); err != nil {
		t.Fatal(err)
	}
	if _, seq, err := client.Apply(t.Context(), catalog); err != nil || seq != 2 {
		t.Fatal("new APK rejected", err)
	}
	put(t, apk, []byte("wrong"))
	if _, _, err = client.Apply(t.Context(), catalog); err == nil {
		t.Fatal("accepted wrong installed APK")
	}
}

func TestWindowsCatalogCompatibility(t *testing.T) {
	c, root, raw := releaseTest(t, 1)
	serve(t, c, root)
	combined := append(bytes.Clone(raw[:len(raw)-1]), []byte(`,"platforms":{"android-arm64":{"key":"test-only"}}}`)...)
	if _, _, err := c.Apply(t.Context(), combined); err != nil {
		t.Fatal(err)
	}
	receipt, err := c.receipt()
	if err != nil || bytes.Contains(receipt, []byte("platforms")) || bytes.Contains(receipt, []byte("key")) {
		t.Fatal("release key or catalog persisted")
	}
	if downloadName(target, 1, "ui") == downloadName("darwin-arm64", 1, "ui") {
		t.Fatal("shared URL with independent keys")
	}
}
