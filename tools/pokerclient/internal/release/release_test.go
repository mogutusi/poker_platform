package release

import (
	"bytes"
	"crypto/elliptic"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync/atomic"
	"testing"
	"testing/fstest"

	"github.com/emmansun/gmsm/sm2"
)

func file(t *testing.T, path string) []byte {
	t.Helper()
	body, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return body
}

func put(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

func bundle(t *testing.T, build string) string {
	t.Helper()
	dir := t.TempDir()
	var entries []map[string]any
	for _, item := range [][3]string{{"/", "html", build}, {"/", "rsc", "unmodified"}} {
		body := []byte(item[2])
		put(t, filepath.Join(dir, digest(body)), body)
		entries = append(entries, map[string]any{"path": item[0], "type": item[1], "sha256": digest(body), "size": len(body)})
	}
	b, err := json.Marshal(map[string]any{"version": 2, "build": build, "entries": entries})
	if err != nil {
		t.Fatal(err)
	}
	put(t, filepath.Join(dir, "login.json"), b)
	return dir
}

func releaseTest(t *testing.T, ver uint64) (*Client, string, []byte) {
	t.Helper()
	// Use Go's existing PE parser fixture on Unix. Never run a test executable.
	exe := filepath.Join(runtime.GOROOT(), "src", "debug", "pe", "testdata", "gcc-amd64-mingw-exec")
	if runtime.GOOS == "windows" {
		exe, _ = os.Executable()
	}
	priv, err := sm2.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	out := filepath.Join(t.TempDir(), "release")
	if err := Publish(priv, 2, ver, bundle(t, "release2"), exe, out); err != nil {
		t.Fatal(err)
	}
	seed := fstest.MapFS{"bundle/" + digest([]byte("unmodified")): {Data: []byte("unmodified")}}
	c := &Client{Dir: t.TempDir(), PublicKey: hex.EncodeToString(elliptic.MarshalCompressed(priv.Curve, priv.X, priv.Y)), Seed: seed, SeedSeq: 1, ExeVersion: 1}
	return c, filepath.Join(out, "public"), file(t, filepath.Join(out, "metadata.json"))
}

func serve(t *testing.T, c *Client, dir string) *atomic.Int32 {
	t.Helper()
	var count atomic.Int32
	static := http.StripPrefix("/client/releases/", http.FileServer(http.Dir(dir)))
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		count.Add(1)
		if r.Method != "GET" || r.URL.RawQuery != "" {
			t.Error("unexpected object request")
		}
		static.ServeHTTP(w, r)
	}))
	t.Cleanup(s.Close)
	c.Site = s.URL
	return &count
}

func TestCASRoundTrip(t *testing.T) {
	c, dir, raw := releaseTest(t, 1)
	count := serve(t, c, dir)
	if _, seq, err := c.Current(); err != nil || seq != 1 {
		t.Fatalf("seed %d %v", seq, err)
	}
	tree, seq, err := c.Apply(t.Context(), raw)
	if err != nil || seq != 2 {
		t.Fatalf("apply %d %v", seq, err)
	}
	k := "bundle/" + digest([]byte("release2"))
	body, err := fs.ReadFile(tree, k)
	if err != nil || string(body) != "release2" {
		t.Fatal("missing new content", err)
	}
	if _, err := fs.ReadFile(tree, "bundle/../active.json"); err == nil {
		t.Fatal("foreign object exposed")
	}
	for range 2 {
		if _, seq, err = c.Apply(t.Context(), raw); err != nil || seq != 2 {
			t.Fatal(err)
		}
	}
	if count.Load() != 1 {
		t.Fatal("unchanged objects fetched", count.Load())
	}
	receipt, err := c.receipt()
	if err != nil || bytes.Contains(receipt, []byte(`"key"`)) {
		t.Fatal("asset key stored on disk", err)
	}
	c.SeedSeq = 3
	if _, _, err = c.Apply(t.Context(), raw); err == nil {
		t.Fatal("seed downgrade")
	}
	c.SeedSeq = 1
	put(t, filepath.Join(c.Dir, "objects", digest(body)), []byte("invalid"))
	if _, _, err = c.Current(); err == nil {
		t.Fatal("accepted corrupt cache")
	}
}

func TestBadMetadataNeverFetches(t *testing.T) {
	c, dir, raw := releaseTest(t, 1)
	count := serve(t, c, dir)
	for _, change := range []func(*envelope){
		func(e *envelope) { e.Signature[0] ^= 1 },
		func(e *envelope) { e.Signed[len(e.Signed)-2] ^= 1 },
		func(e *envelope) { e.Seq++ },
		func(e *envelope) { e.Key = nil },
	} {
		var env envelope
		if err := json.Unmarshal(raw, &env); err != nil {
			t.Fatal(err)
		}
		change(&env)
		b, _ := json.Marshal(env)
		if _, _, err := c.Apply(t.Context(), b); err == nil {
			t.Fatal("accepted malformed release")
		}
	}
	c.PublicKey = ""
	if _, _, err := c.Apply(t.Context(), raw); err == nil {
		t.Fatal("accepted update without public key")
	}
	if count.Load() != 0 {
		t.Fatal("malformed data triggered downloads")
	}
}

func TestFailedUpdateLeavesSeed(t *testing.T) {
	c, dir, raw := releaseTest(t, 1)
	count := serve(t, c, dir)
	asset := filepath.Join(dir, objectName(2, digest([]byte("release2"))))
	orig := file(t, asset)
	bad := bytes.Clone(orig)
	bad[len(bad)-1] ^= 1
	for _, data := range [][]byte{orig[:8], bad, orig} {
		put(t, asset, data)
		c.Validate = func(fs.FS) error { return errors.New("incompatible UI") }
		if _, _, err := c.Apply(t.Context(), raw); err == nil {
			t.Fatal("accepted bad update")
		}
		if _, seq, err := c.Current(); err != nil || seq != 1 {
			t.Fatal("broken seed")
		}
	}
	c.Validate = nil
	if _, seq, err := c.Apply(t.Context(), raw); err != nil || seq != 2 {
		t.Fatal("retry failed", err)
	}
	if count.Load() != 3 {
		t.Fatal("bad objects cached or verified object lost", count.Load())
	}
}

func TestCrossSiteRedirectRejected(t *testing.T) {
	c, dir, raw := releaseTest(t, 1)
	count := serve(t, c, dir)
	h := http.RedirectHandler(c.Site+"/other", http.StatusFound)
	s := httptest.NewServer(h)
	defer s.Close()
	c.Site = s.URL
	if _, _, err := c.Apply(t.Context(), raw); err == nil || count.Load() != 0 {
		t.Fatal("followed a redirect")
	}
}

// Inspect, but never execute, the queued test binary. Verify that a stale
// environment cannot affect either kind of handoff.
func checkHandoff(t *testing.T, c *Client, trial string) {
	t.Helper()
	t.Setenv(waitingEnv, "0")
	t.Setenv(trialEnv, "stale")
	t.Setenv(strings.ToLower(trialEnv), "also-stale")
	next := c.next.Swap(nil)
	if next == nil {
		t.Fatal("missing queued launcher")
	}
	cmd, err := c.nextCommand(next, []string{"-rebind"})
	if err != nil {
		t.Fatal(err)
	}
	if cmd.Process != nil || cmd.Stdin != os.Stdin || cmd.Stdout != os.Stdout || cmd.Stderr != os.Stderr {
		t.Fatal("unexpected process or lost console")
	}
	if trial == "" && (len(cmd.Args) != 2 || cmd.Args[1] != "-rebind") ||
		trial != "" && len(cmd.Args) != 1 {
		t.Fatal("rebind was lost on dispatch or repeated after upgrade")
	}
	var markers, trials int
	for _, item := range cmd.Env {
		name, value, _ := strings.Cut(item, "=")
		if strings.EqualFold(name, waitingEnv) {
			markers++
			if value != "1" {
				t.Fatal("invalid waiting parent marker")
			}
		}
		if strings.EqualFold(name, trialEnv) {
			trials++
			if value != trial {
				t.Fatal("stale trial forwarded")
			}
		}
	}
	if markers != 1 || trial == "" && trials != 0 || trial != "" && trials != 1 {
		t.Fatal("missing or duplicate handoff marker")
	}
}

func TestEXETwoPhaseActivation(t *testing.T) {
	c, dir, raw := releaseTest(t, 2)
	count := serve(t, c, dir)
	c.Validate = func(fs.FS) error { return errors.New("this UI requires the new client") }
	if _, _, err := c.Apply(t.Context(), raw); !errors.Is(err, ErrRestart) {
		t.Fatal("trial handoff not queued", err)
	}
	if count.Load() != 2 {
		t.Fatal("unexpected fetch count", count.Load())
	}
	if _, seq, err := c.Current(); err != nil || seq != 1 {
		t.Fatal("previous release not preserved")
	}
	_, d, err := verify(raw, c.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = verifiedBinary(c.binary(d), d.Exe); err != nil {
		t.Fatal(err)
	}
	trials, _ := filepath.Glob(filepath.Join(c.Dir, "trial-*.json"))
	if len(trials) != 1 {
		t.Fatalf("missing trial %v", trials)
	}
	id := digest(file(t, trials[0]))
	t.Run("trial", func(t *testing.T) { checkHandoff(t, c, id) })
	t.Setenv(trialEnv, id)
	c.ExeVersion = 2
	c.SeedSeq = 2
	if _, _, err := c.Current(); err == nil || c.candidate != nil {
		t.Fatal("new EXE skipped UI validation")
	}
	c.Validate = nil
	if _, seq, err := c.Current(); err != nil || seq != 2 {
		t.Fatal("failed trial", err)
	}
	if b, _ := c.receipt(); b != nil {
		t.Fatal("trial committed before ready")
	}
	if err = c.Ready(); err != nil {
		t.Fatal(err)
	}
	if _, seq, err := c.Current(); err != nil || seq != 2 {
		t.Fatal("release not committed", err)
	}
	if _, seq, err := c.Apply(t.Context(), raw); err != nil || seq != 2 || count.Load() != 2 {
		t.Fatal("restarted for same release", err)
	}
	c.ExeVersion = 1
	c.SeedSeq = 1
	if _, _, err = c.Current(); !errors.Is(err, ErrRestart) {
		t.Fatal("startup dispatch not queued", err)
	}
	t.Run("installed", func(t *testing.T) { checkHandoff(t, c, "") })
	if _, _, err = c.Current(); !errors.Is(err, ErrRestart) {
		t.Fatal("startup dispatch not queued", err)
	}
	put(t, c.binary(d), []byte("bad"))
	if err = c.RunNext(); err == nil || c.next.Load() != nil {
		t.Fatal("failed to recheck the EXE after shutdown or clear the queue")
	}
	if err = c.RunNext(); err != nil {
		t.Fatal("consumed queue was reused", err)
	}
	if _, _, err = c.Current(); err == nil {
		t.Fatal("accepted tampered EXE")
	}
}

func TestQueuedTrialRechecksReceipt(t *testing.T) {
	c, dir, raw := releaseTest(t, 2)
	serve(t, c, dir)
	if _, _, err := c.Apply(t.Context(), raw); !errors.Is(err, ErrRestart) {
		t.Fatal(err)
	}
	next := c.next.Load()
	put(t, filepath.Join(c.Dir, "trial-"+next.receiptHash+".json"), []byte("bad"))
	if err := c.RunNext(); err == nil || c.next.Load() != nil {
		t.Fatal("accepted modified trial")
	}
	if _, seq, err := c.Current(); err != nil || seq != 1 {
		t.Fatal("invalid trial changed last good release")
	}
}

func TestRejectInvalidManifest(t *testing.T) {
	for _, hash := range []string{"../bad", "", digest([]byte("x"))} {
		raw := fmt.Appendf(nil, `{"version":2,"build":"test","entries":[{"path":"/","type":"html","size":9999999999,"sha256":"%s"}]}`, hash)
		if _, err := parseUI(raw); err == nil {
			t.Error("invalid manifest accepted")
		}
	}
}
