package vault

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"time"
)

const pendingLifetime = 30 * time.Minute

var errPending = errors.New("暂存的绑定已过期或发生变化，请重新绑定")

func baseID(previous []byte) string {
	sum := sha256.Sum256(previous)
	return hex.EncodeToString(sum[:])
}

func (p *Profile) pendingPath() string {
	return filepath.Join(filepath.Dir(p.path), "pending.bin")
}

func unexpired(until int64) bool {
	now := time.Now()
	return now.Unix() < until && until <= now.Add(pendingLifetime).Unix()
}

func (p *Profile) Pending() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	return !p.closed && p.pending != nil && unexpired(p.saved.Expires)
}

func readOptional(path string) ([]byte, error) {
	b, err := read(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	return b, err
}

func removeIfSame(path string, expected []byte) {
	if current, err := read(path); err == nil && bytes.Equal(current, expected) {
		// A promoted record's base no longer matches, even if Windows has
		// temporarily locked the old pending file against deletion.
		_ = os.Remove(path)
	}
}

// resume returns only the encrypted handoff. Authentication happens in
// Unlock, after the player has re-entered the game password.
func resume(dir, site string) *Profile {
	p := &Profile{path: filepath.Join(dir, "vault.bin"), site: site}
	raw, err := read(p.pendingPath())
	if err != nil || !p.saved.decode(raw, site) {
		return nil
	}
	base, err := readOptional(p.path)
	if err != nil {
		return nil
	}
	if !unexpired(p.saved.Expires) || p.saved.Base != baseID(base) {
		removeIfSame(p.pendingPath(), raw)
		return nil
	}
	p.Name, p.previous, p.pending = p.saved.Name, base, raw
	return p
}

func (p *Profile) currentPending() bool {
	pending, err := read(p.pendingPath())
	if err != nil || !bytes.Equal(pending, p.pending) || !unexpired(p.saved.Expires) {
		return false
	}
	base, err := readOptional(p.path)
	return err == nil && bytes.Equal(p.previous, base)
}

// Stage runs after authenticating the server but before starting a new EXE.
// It never commits login credentials or extends a pending record's lifetime.
func (p *Profile) Stage(password string, key []byte) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.closed {
		return errClosed
	}
	if p.pending != nil && !p.currentPending() {
		return errPending
	}
	if p.candidate == nil {
		return nil
	}
	if !bytes.Equal(p.candidate, key) {
		return errRecord
	}
	previous, err := readOptional(p.pendingPath())
	if err != nil {
		return err
	}
	r, raw, err := p.seal(password, key, time.Now().Add(pendingLifetime).Unix())
	if err != nil {
		return err
	}
	base, err := readOptional(p.path)
	if err != nil {
		return err
	}
	if !bytes.Equal(base, p.previous) {
		return errPending
	}
	if err = replace(p.pendingPath(), previous, raw); err != nil {
		return err
	}
	p.saved, p.pending = r, raw
	clear(p.candidate)
	p.candidate = nil
	return nil
}
