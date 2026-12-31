package release

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"sync/atomic"
)

// Client owns one installation. Dir must be an absolute, stable, per-user
// directory independent of the running EXE's path. Serialize calls per client.
type Client struct {
	Dir, Site, PublicKey string
	// Empty Target is the original Windows desktop protocol. Android must
	// hash the APK supplied by the OS, never /proc/self/exe (the Java host).
	Target, PackagePath string
	Installer           func(string) error
	Seed                fs.FS
	SeedSeq, ExeVersion uint64
	// Validate allows the application to check the complete route tree before
	// committing a UI-only update.
	Validate func(fs.FS) error
	// Called only for a newer signed release, before the first download.
	OnUpdate func(seq uint64, program bool)

	candidate []byte
	next      atomic.Pointer[handoff]
}

// ErrRestart requests a synchronous RunNext after the application has quit.
// No child process is started from a WebView handler.
var ErrRestart = errors.New("verified launcher ready for handoff")

const trialEnv = "POKER_CLIENT_TRIAL"

func (c *Client) receipt() ([]byte, error) {
	b, err := boundedRead(filepath.Join(c.Dir, "active.json"), maxMetadata)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err == nil && len(b) == 0 {
		return nil, errors.New("empty release receipt")
	}
	return b, err
}

// Current opens only the last committed release, except inside a newly
// launched trial process. The installed seed keeps serving as the dispatcher.
func (c *Client) Current() (fs.FS, uint64, error) {
	if !filepath.IsAbs(c.Dir) || c.Seed == nil || c.ExeVersion == 0 {
		return nil, 0, errors.New("invalid release settings")
	}
	raw, err := c.receipt()
	if err != nil {
		return nil, 0, err
	}
	trial := os.Getenv(trialEnv)
	if trial != "" {
		if !validHash(trial) {
			return nil, 0, errors.New("invalid release trial")
		}
		next, err := boundedRead(filepath.Join(c.Dir, "trial-"+trial+".json"), maxMetadata)
		if err != nil || digest(next) != trial {
			return nil, 0, errors.New("missing release trial")
		}
		_, d, err := verifyTarget(next, c.PublicKey, c.platform())
		if err != nil || d.ExeVersion != c.ExeVersion || d.Seq < c.SeedSeq {
			return nil, 0, errors.New("incorrect release trial")
		}
		if err := c.newer(raw, d); err != nil {
			return nil, 0, err
		}
		raw = next
	}
	if raw == nil {
		return c.Seed, c.SeedSeq, nil
	}
	_, d, err := verifyTarget(raw, c.PublicKey, c.platform())
	if err != nil {
		return nil, 0, err
	}
	if d.Seq < c.SeedSeq {
		if d.ExeVersion > c.ExeVersion {
			return nil, 0, errors.New("seed EXE version rollback")
		}
		return c.Seed, c.SeedSeq, nil
	}
	if d.ExeVersion > c.ExeVersion {
		return nil, d.Seq, c.queue(d, raw, false)
	}
	if d.ExeVersion != c.ExeVersion || !c.runningMatches(d.Exe) {
		return nil, 0, errors.New("running EXE does not match release")
	}
	tree, err := c.prepare(context.Background(), d, nil)
	if trial != "" && err == nil {
		c.candidate = raw
	}
	return tree, d.Seq, err
}

func (c *Client) newer(active []byte, next descriptor) error {
	if active == nil {
		return nil
	}
	_, old, err := verifyTarget(active, c.PublicKey, c.platform())
	if err != nil {
		return err
	}
	if next.Seq <= old.Seq || next.ExeVersion < old.ExeVersion ||
		(next.ExeVersion == old.ExeVersion && next.Exe != old.Exe) {
		return errors.New("release rollback or conflicting EXE version")
	}
	return nil
}

// Apply accepts the decrypted bootstrap metadata. Only a signed, strictly
// newer descriptor can lead to a download. The active pointer moves last.
func (c *Client) Apply(ctx context.Context, raw json.RawMessage) (fs.FS, uint64, error) {
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		return c.Current()
	}
	selected, err := selectRelease(raw, c.platform())
	if err != nil {
		return nil, 0, err
	}
	env, d, err := verifyTarget(selected, c.PublicKey, c.platform())
	if err != nil {
		return nil, 0, err
	}
	defer clear(env.Key)
	if !filepath.IsAbs(c.Dir) || c.Seed == nil || d.Seq < c.SeedSeq || d.ExeVersion < c.ExeVersion {
		return nil, 0, errors.New("invalid client or release rollback")
	}
	active, err := c.receipt()
	if err != nil {
		return nil, 0, err
	}
	if active != nil {
		prev, _, err := verifyTarget(active, c.PublicKey, c.platform())
		if err != nil {
			return nil, 0, err
		}
		if bytes.Equal(env.Signed, prev.Signed) {
			return c.Current()
		}
		if err := c.newer(active, d); err != nil {
			return nil, 0, err
		}
	}
	if d.ExeVersion == c.ExeVersion && !c.runningMatches(d.Exe) {
		return nil, 0, errors.New("release changed EXE without incrementing version")
	}
	if d.Seq == c.SeedSeq {
		ui, err := fs.ReadFile(c.Seed, "bundle/login.json")
		m, decodeErr := unpack(d.Manifest, maxManifest)
		if d.ExeVersion != c.ExeVersion || err != nil || decodeErr != nil || !bytes.Equal(ui, m) {
			return nil, 0, errors.New("conflicting seed release")
		}
		return c.Seed, d.Seq, nil
	}
	if len(env.Key) != 16 {
		return nil, 0, errors.New("missing SM4 asset key")
	}
	key := env.Key
	env.Key = nil
	signed, err := json.Marshal(env)
	if err != nil {
		return nil, 0, err
	}
	if c.OnUpdate != nil {
		c.OnUpdate(d.Seq, d.ExeVersion > c.ExeVersion)
	}
	tree, err := c.prepare(ctx, d, key)
	if err != nil {
		return nil, 0, err
	}
	if d.ExeVersion > c.ExeVersion {
		if err := c.stageEXE(ctx, d, key); err != nil {
			return nil, 0, err
		}
		id := digest(signed)
		if err := atomicWrite(filepath.Join(c.Dir, "trial-"+id+".json"), signed, 0600); err != nil {
			return nil, 0, err
		}
		return nil, d.Seq, c.queue(d, signed, true)
	}
	if err := atomicWrite(filepath.Join(c.Dir, "active.json"), signed, 0600); err != nil {
		return nil, 0, err
	}
	return tree, d.Seq, nil
}

// Ready commits a trial after the new process has loaded the verified UI.
// A failed start never changes the old executable or its active receipt.
func (c *Client) Ready() error {
	if len(c.candidate) == 0 {
		return nil
	}
	_, d, err := verifyTarget(c.candidate, c.PublicKey, c.platform())
	if err != nil {
		return err
	}
	active, err := c.receipt()
	if err != nil {
		return err
	}
	if err := c.newer(active, d); err != nil {
		return err
	}
	if err := atomicWrite(filepath.Join(c.Dir, "active.json"), c.candidate, 0600); err != nil {
		return err
	}
	_ = os.Remove(filepath.Join(c.Dir, "trial-"+digest(c.candidate)+".json"))
	c.candidate = nil
	return os.Unsetenv(trialEnv)
}

func (c *Client) binary(d descriptor) string {
	base := filepath.Join(c.Dir, "bin", "Poker-"+d.Exe.SHA256)
	switch d.Target {
	case "darwin-arm64", "darwin-amd64":
		return filepath.Join(base+".app", "Contents", "MacOS", "PokerVerify")
	case "android-arm64", "android-amd64":
		return base + ".apk"
	}
	return base + ".exe"
}
