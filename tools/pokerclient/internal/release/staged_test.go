package release

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"poker_platform/tools/pokerclient/internal/bootstrap"
)

// Optional pre/postflight, invoked only by an operator on the deployment host.
// No player account or database access. Generate a throwaway proof for the
// installed helper over its private stdin pipe and check both public pins.
func TestStagedWindows(t *testing.T) {
	mode := os.Getenv("POKER_CHECK_DESKTOP")
	if mode != "staged" && mode != "active" && mode != "catalog" {
		t.Skip("requires staged trial service")
	}
	dir := "../.."
	raw := file(t, dir+"/bundle/login.json")
	var manifest manifest
	if json.Unmarshal(raw, &manifest) != nil || filepath.Base(manifest.Build) != manifest.Build || strings.Contains(manifest.Build, "..") {
		t.Fatal("bad manifest")
	}
	stage := "/opt/poker-trial/releases/" + manifest.Build
	if mode == "active" || mode == "catalog" {
		stage = "/opt/poker-trial/current"
	}
	priv := stage + "/service/"
	user := make([]byte, 16)
	rand.Read(user)
	a, err := bootstrap.Begin("local-check", user, time.Now())
	if err != nil {
		t.Fatal(err)
	}
	input, _ := json.Marshal(struct {
		bootstrap.Hello
		Key string `json:"key"`
	}{a.Hello, hex.EncodeToString(user)})
	releaseFile := priv + "metadata.json"
	if mode == "catalog" {
		// Verify pending release signatures, binaries and encrypted downloads.
		// Active mode additionally checks the installed bootstrap and online pin.
		checkCatalog(t, file(t, dir+"/out/catalog/metadata.json"), mode, stage, raw)
		return
	}
	cmd := exec.Command("sudo", "-n", "-u", "poker_trial", "env", "POKER_BOOTSTRAP_KEY=/etc/poker-trial/bootstrap-v1.key", "POKER_BOOTSTRAP_RELEASE="+releaseFile, priv+"boothelper")
	cmd.Stdin = bytes.NewReader(input)
	result, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	var answer struct {
		Reply bootstrap.Reply `json:"reply"`
	}
	if err := json.Unmarshal(result, &answer); err != nil {
		t.Fatal("bad helper output")
	}
	pub, err := hex.DecodeString(strings.TrimSpace(string(file(t, dir+"/pins/online.pub"))))
	if err != nil {
		t.Fatal(err)
	}
	s, err := a.Accept(answer.Reply, user, pub, time.Now())
	if err != nil {
		t.Fatal("server pin mismatch")
	}
	defer s.Close()
	checkCatalog(t, s.Release, mode, stage, raw)
}

func checkCatalog(t *testing.T, data []byte, mode, stage string, raw []byte) {
	t.Helper()
	dir := "../.."
	releaseKey := strings.TrimSpace(string(file(t, dir+"/pins/release.pub")))
	var catalog struct {
		Platforms map[string]json.RawMessage `json:"platforms"`
	}
	if json.Unmarshal(data, &catalog) != nil {
		t.Fatal("invalid catalog")
	}
	multi := len(catalog.Platforms) > 0
	source := "live"
	if multi {
		source = "catalog"
	}
	if !bytes.Equal(data, bytes.TrimSpace(file(t, dir+"/out/"+source+"/metadata.json"))) {
		t.Fatal("metadata differs")
	}
	site := "http://192.168.31.219:18443"
	if mode == "catalog" {
		server := httptest.NewServer(http.StripPrefix("/client/releases/", http.FileServer(http.Dir(dir+"/out/catalog/public"))))
		defer server.Close()
		site = server.URL
	}
	if mode == "staged" {
		server := httptest.NewServer(http.FileServer(http.Dir(stage + "/www")))
		defer server.Close()
		site = server.URL
	}
	platforms := []string{target}
	if multi {
		if len(catalog.Platforms) != 3 {
			t.Fatal("unexpected catalog size")
		}
		platforms = append(platforms, "android-arm64", "darwin-arm64", "darwin-amd64")
	}
	for _, platform := range platforms {
		t.Run(platform, func(t *testing.T) {
			selected, err := selectRelease(data, platform)
			if err != nil {
				t.Fatal(err)
			}
			env, d, err := verifyTarget(selected, releaseKey, platform)
			if err != nil || len(env.Key) != 16 {
				t.Fatal("missing signed release", err)
			}
			exePath := dir + "/out/PokerVerify-" + platform
			want := raw
			if platform == target {
				exePath = dir + "/out/PokerVerify.exe"
				if multi {
					base, old, err := verify(file(t, dir+"/out/live/metadata.json"), releaseKey)
					if err != nil || !bytes.Equal(env.Signed, base.Signed) || !bytes.Equal(env.Signature, base.Signature) || !bytes.Equal(env.Key, base.Key) {
						t.Fatal("Windows release differs")
					}
					want, err = unpack(old.Manifest, maxManifest)
					if err != nil {
						t.Fatal(err)
					}
				}
			}
			if isAndroid(platform) {
				exePath += ".apk"
			}
			local, err := unpack(d.Manifest, maxManifest)
			if err != nil || !bytes.Equal(local, want) {
				t.Fatal("wrong UI")
			}
			if _, err := verifiedProgram(exePath, d); err != nil {
				t.Fatal(err)
			}
			objects, err := parseUI(local)
			if err != nil {
				t.Fatal(err)
			}
			c := Client{Site: site, Target: platform}
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
			defer cancel()
			for _, obj := range append(objects, d.Exe) {
				if _, err = c.fetch(ctx, d.Seq, obj, env.Key); err != nil {
					t.Fatal(err)
				}
			}
			t.Logf("Verified signed %s release, program and all %d UI objects via %s", platform, len(objects), mode)
		})
	}
}
