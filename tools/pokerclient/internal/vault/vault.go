// Package vault keeps K_user outside the WebView. The login password unlocks
// the local copy. Only a successful server login authorises Commit.
package vault

import (
	"bytes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"

	"github.com/emmansun/gmsm/sm4"
	"golang.org/x/crypto/argon2"
)

const (
	version   = 1
	keySize   = 16
	maxRecord = 16 << 10
)

var (
	errRecord = errors.New("本机密钥记录与站点或账号不匹配，或已损坏，请重新绑定")
	errUnlock = errors.New("无法解锁本机密钥，请核对密码。在别处改过密码时可用本机旧密码解锁，或重新绑定")
	errClosed = errors.New("本机密钥已关闭")
)

type record struct {
	Version int    `json:"version"`
	Site    string `json:"site"`
	Name    string `json:"name"`
	Salt    []byte `json:"salt"`
	Nonce   []byte `json:"nonce"`
	Box     []byte `json:"box"`
	// Only pending credentials carry a deadline and a reference to the
	// unchanged previous vault. Both are authenticated, along with site/name.
	Expires int64  `json:"expires,omitempty"`
	Base    string `json:"base,omitempty"`
}

type Profile struct {
	Name string // immutable after New

	mu         sync.Mutex
	path, site string
	previous   []byte // Original encrypted file. Do not overwrite another launcher’s changes.
	saved      record
	pending    []byte // exact encrypted pending file, for conditional promotion and cleanup
	candidate  []byte // present only before a first successful login or rebind
	closed     bool
}

func validText(s string) bool {
	return utf8.ValidString(s) && strings.TrimSpace(s) != "" && strings.IndexFunc(s, unicode.IsControl) < 0
}

func validName(name string) bool {
	return validText(name) && utf8.RuneCountInString(name) <= 15
}

// New loads a saved profile when key is nil (name may be empty), or stages
// a console key without deleting any existing profile. The caller owns key.
func New(dir, site, name string, key []byte) (*Profile, error) {
	if dir == "" || !validText(site) || len(site) > 2048 {
		return nil, errRecord
	}
	p := &Profile{path: filepath.Join(dir, "vault.bin"), site: site}
	raw, err := read(p.path)
	if err != nil && !(key != nil && errors.Is(err, os.ErrNotExist)) {
		return nil, err
	}
	p.previous = raw
	if key != nil {
		if !validName(name) || len(key) != keySize {
			return nil, errRecord
		}
		p.Name, p.candidate = name, bytes.Clone(key)
		return p, nil
	}
	r := &p.saved
	if !r.decode(raw, site) || r.Expires != 0 || r.Base != "" || (name != "" && r.Name != name) {
		return nil, errRecord
	}
	p.Name = r.Name
	return p, nil
}

func (r *record) decode(raw []byte, site string) bool {
	return json.Unmarshal(raw, r) == nil && r.Version == version && r.Site == site &&
		validName(r.Name) && len(r.Salt) == 16 && len(r.Nonce) == 12 && len(r.Box) == keySize+16
}

func (p *Profile) Saved() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	return !p.closed && p.saved.Version == version && p.pending == nil
}

// v1 fixes the KDF parameters. No memory or work factors come from disk.
func aead(password string, salt []byte) (cipher.AEAD, error) {
	if password == "" || !utf8.ValidString(password) {
		return nil, errUnlock
	}
	pw := []byte(password)
	defer clear(pw)
	local := argon2.IDKey(pw, salt, 3, 32*1024, 1, keySize)
	defer clear(local)
	block, err := sm4.NewCipher(local)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

func (p *Profile) aad(r *record) []byte {
	// NUL is rejected in both identifiers.
	aad := "poker.client.vault.v1\x00" + p.site + "\x00" + p.Name
	if r.Expires != 0 {
		aad += "\x00pending\x00" + strconv.FormatInt(r.Expires, 10) + "\x00" + r.Base
	}
	return []byte(aad)
}

// Unlock returns an independent copy. The caller should clear it after login.
func (p *Profile) Unlock(password string) ([]byte, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.closed {
		return nil, errClosed
	}
	if p.candidate != nil {
		return bytes.Clone(p.candidate), nil
	}
	return p.open(password)
}

func (p *Profile) open(password string) ([]byte, error) {
	r := &p.saved
	if r.Version != version {
		return nil, errRecord
	}
	if p.pending != nil && !p.currentPending() {
		return nil, errPending
	}
	g, err := aead(password, r.Salt)
	if err != nil {
		return nil, err
	}
	key, err := g.Open(nil, r.Nonce, r.Box, p.aad(r))
	if err != nil {
		return nil, errUnlock
	}
	return key, nil
}

// Commit runs only after server authentication. Its password is the current
// login password, even if Unlock used the previous password on this device.
func (p *Profile) Commit(password string, key []byte) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.closed {
		return errClosed
	}
	if len(key) != keySize || (p.candidate != nil && !bytes.Equal(key, p.candidate)) {
		return errRecord
	}
	if p.pending != nil {
		original, err := p.open(password)
		if err != nil {
			return err
		}
		defer clear(original)
		if !bytes.Equal(original, key) {
			return errRecord
		}
	}
	return p.store(password, key)
}

// Rewrap runs after a confirmed password change. On failure, the previous
// password can still unlock this device's key for a subsequent login.
func (p *Profile) Rewrap(oldPassword, newPassword string) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.closed {
		return errClosed
	}
	if p.pending != nil || p.candidate != nil {
		return errRecord
	}
	key, err := p.open(oldPassword)
	if err != nil {
		return err
	}
	defer clear(key)
	return p.store(newPassword, key)
}

func (p *Profile) seal(password string, key []byte, expires int64) (record, []byte, error) {
	r := record{Version: version, Site: p.site, Name: p.Name, Salt: make([]byte, 16), Nonce: make([]byte, 12)}
	if expires != 0 {
		r.Expires = expires
		r.Base = baseID(p.previous)
	}
	rand.Read(r.Salt)
	rand.Read(r.Nonce)
	g, err := aead(password, r.Salt)
	if err != nil {
		return record{}, nil, err
	}
	r.Box = g.Seal(nil, r.Nonce, key, p.aad(&r))
	raw, err := json.Marshal(r)
	return r, raw, err
}

func (p *Profile) store(password string, key []byte) error {
	r, raw, err := p.seal(password, key, 0)
	if err != nil {
		return err
	}
	if p.pending != nil && !p.currentPending() {
		return errPending
	}
	if err = replace(p.path, p.previous, raw); err != nil {
		return err
	}
	if p.pending != nil {
		removeIfSame(p.pendingPath(), p.pending)
		p.pending = nil
	}
	p.saved, p.previous = r, raw
	clear(p.candidate)
	p.candidate = nil
	return nil
}

func (p *Profile) Close() {
	p.mu.Lock()
	defer p.mu.Unlock()
	clear(p.candidate)
	p.candidate = nil
	p.closed = true
}

func read(path string) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > maxRecord {
		return nil, errRecord
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	raw, err := io.ReadAll(io.LimitReader(f, maxRecord+1))
	if len(raw) > maxRecord {
		return nil, errRecord
	}
	return raw, err
}

func replace(path string, previous, raw []byte) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, ".vault-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.Write(raw)
	if err == nil {
		err = tmp.Sync()
	}
	closeErr := tmp.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	current, err := read(path)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if !bytes.Equal(previous, current) {
		return errors.New("本机密钥记录已变化，请重启客户端")
	}
	return os.Rename(tmp.Name(), path)
}
