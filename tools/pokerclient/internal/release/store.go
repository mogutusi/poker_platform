package release

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"time"
)

func atomicWrite(path string, data []byte, mode fs.FileMode) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, ".pending-")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	defer tmp.Close()
	if _, err = tmp.Write(data); err != nil {
		return err
	}
	if err = tmp.Chmod(mode); err != nil {
		return err
	}
	if err = tmp.Sync(); err != nil {
		return err
	}
	if err = tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), path)
}

// Return only the files selected by this specific signed snapshot.
type snapshot map[string]string

func (s snapshot) Open(name string) (fs.File, error) {
	file, ok := s[name]
	if !ok {
		return nil, fs.ErrNotExist
	}
	return os.Open(file)
}

func (c *Client) prepare(ctx context.Context, d descriptor, key []byte) (fs.FS, error) {
	m, err := unpack(d.Manifest, maxManifest)
	if err != nil {
		return nil, err
	}
	objects, err := parseUI(m)
	if err != nil {
		return nil, err
	}
	dir := filepath.Join(c.Dir, "objects")
	tree := snapshot{}
	for _, obj := range objects {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		name := "bundle/" + obj.SHA256
		dest := filepath.Join(dir, obj.SHA256)
		tree[name] = dest
		b, err := boundedRead(dest, obj.Size)
		if err == nil && obj.valid(b) {
			continue
		}
		b, err = fs.ReadFile(c.Seed, name)
		if err != nil || !obj.valid(b) {
			if key == nil {
				return nil, errors.New("cached resource failed verification")
			}
			b, err = c.fetch(ctx, d.Seq, obj, key)
			if err != nil {
				return nil, err
			}
		}
		if err := atomicWrite(dest, b, 0600); err != nil {
			return nil, err
		}
	}
	manifestPath := filepath.Join(dir, digest(m))
	if disk, err := boundedRead(manifestPath, int64(len(m))); err != nil || !bytes.Equal(m, disk) {
		if err = atomicWrite(manifestPath, m, 0600); err != nil {
			return nil, err
		}
	}
	tree["bundle/login.json"] = manifestPath
	// A new executable may support new UI routes. Only the target process
	// should perform application-level checks, before it signals Ready.
	if c.Validate != nil && c.ExeVersion == d.ExeVersion {
		if err := c.Validate(tree); err != nil {
			return nil, err
		}
	}
	return tree, nil
}

var transport = &http.Client{
	Timeout:       90 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func (c *Client) fetch(ctx context.Context, seq uint64, obj object, key []byte) ([]byte, error) {
	base, err := url.Parse(c.Site)
	if err != nil || base.Hostname() == "" || (base.Scheme != "http" && base.Scheme != "https") || base.User != nil ||
		(base.Path != "" && base.Path != "/") || base.RawQuery != "" || base.Fragment != "" || base.ForceQuery {
		return nil, errors.New("invalid update site")
	}
	name := downloadName(c.platform(), seq, obj.SHA256)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, base.JoinPath("client", "releases", name).String(), nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept-Encoding", "identity")
	r, err := transport.Do(req)
	if err != nil {
		return nil, err
	}
	defer r.Body.Close()
	if r.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("release object HTTP %d", r.StatusCode)
	}
	max := obj.Size + (1 << 20)
	ciphertext, err := io.ReadAll(io.LimitReader(r.Body, max+1))
	if err != nil {
		return nil, err
	}
	aead, err := assetCipher(key)
	if err != nil {
		return nil, err
	}
	n := aead.NonceSize()
	if int64(len(ciphertext)) > max || len(ciphertext) < n+aead.Overhead() {
		return nil, errors.New("invalid download length")
	}
	compressed, err := aead.Open(nil, ciphertext[:n], ciphertext[n:], []byte(name))
	if err != nil {
		return nil, errors.New("release object authentication failed")
	}
	body, err := unpack(compressed, obj.Size)
	if err != nil || !obj.valid(body) {
		return nil, errors.New("release object digest mismatch")
	}
	return body, nil
}

func (c *Client) stageEXE(ctx context.Context, d descriptor, key []byte) error {
	if _, err := verifiedProgram(c.binary(d), d); err == nil {
		return nil
	}
	body, err := c.fetch(ctx, d.Seq, d.Exe, key)
	if err != nil {
		return err
	}
	if err = checkProgram(d.Target, body); err != nil {
		return err
	}
	return atomicWrite(c.binary(d), body, 0700)
}

func verifiedBinary(path string, obj object) ([]byte, error) {
	return verifiedProgram(path, descriptor{Target: target, Exe: obj})
}

func verifiedProgram(path string, d descriptor) ([]byte, error) {
	obj := d.Exe
	b, err := boundedRead(path, obj.Size)
	if err != nil {
		return nil, err
	}
	if !obj.valid(b) {
		return nil, errors.New("executable digest mismatch")
	}
	return b, checkProgram(d.Target, b)
}

func (c *Client) runningMatches(obj object) bool {
	if runtime.GOOS == "linux" && c.platform() == target {
		return true // Windows protocol tested by the loopback-only Linux preview.
	}
	exe := c.PackagePath
	if !isAndroid(c.platform()) {
		var err error
		exe, err = os.Executable()
		if err != nil {
			return false
		}
	}
	if !filepath.IsAbs(exe) {
		return false
	}
	_, err := verifiedProgram(exe, descriptor{Target: c.platform(), Exe: obj})
	return err == nil
}
