// Package release verifies signed per-platform releases before loading an offline UI
// or starting an updated executable. Nothing in here needs a game session.
package release

import (
	"bytes"
	"compress/gzip"
	"crypto/cipher"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"path"
	"strings"

	"github.com/emmansun/gmsm/sm2"
	"github.com/emmansun/gmsm/sm4"
)

const (
	target      = "windows-amd64"
	prefix      = "poker-client-release-v1\x00"
	maxManifest = 2 << 20
	maxMetadata = 4 << 20
	maxUI       = 128 << 20
	maxEXE      = 128 << 20
)

// The outer seq permits cheap filtering by the bootstrap service. It must
// always agree with the signed one. Key is delivered inside the encrypted
// bootstrap response only and is removed before storing a local receipt.
type envelope struct {
	Seq       uint64 `json:"seq"`
	Signed    []byte `json:"signed"`
	Signature []byte `json:"signature"`
	Key       []byte `json:"key,omitempty"`
}

type descriptor struct {
	Target     string `json:"target"`
	Seq        uint64 `json:"seq"`
	ExeVersion uint64 `json:"exe_version"`
	Exe        object `json:"exe"`
	Manifest   []byte `json:"manifest_gzip"`
}

type object struct {
	SHA256 string `json:"sha256"`
	Size   int64  `json:"size"`
}

type manifest struct {
	Version int    `json:"version"`
	Build   string `json:"build"`
	Entries []struct {
		Path string `json:"path"`
		Type string `json:"type"`
		object
	} `json:"entries"`
}

func digest(buf []byte) string {
	h := sha256.Sum256(buf)
	return hex.EncodeToString(h[:])
}

func validHash(id string) bool {
	_, err := hex.DecodeString(id)
	return len(id) == sha256.Size*2 && err == nil && strings.ToLower(id) == id
}

func (obj object) valid(body []byte) bool {
	return int64(len(body)) == obj.Size && digest(body) == obj.SHA256
}

func parseUI(raw []byte) ([]object, error) {
	var m manifest
	if len(raw) > maxManifest || json.Unmarshal(raw, &m) != nil || m.Version != 2 ||
		m.Build == "" || len(m.Entries) > 4096 {
		return nil, errors.New("invalid desktop manifest")
	}
	routes := make(map[[2]string]bool)
	sizes := make(map[string]int64)
	var objects []object
	var total int64
	for _, e := range m.Entries {
		route := [2]string{e.Path, e.Type}
		if !validHash(e.SHA256) || e.Size <= 0 || e.Size > maxUI-total ||
			!strings.HasPrefix(e.Path, "/") || path.Clean(e.Path) != e.Path || routes[route] ||
			(e.Type != "asset" && e.Type != "html" && e.Type != "rsc") {
			return nil, errors.New("invalid desktop asset")
		}
		routes[route] = true
		total += e.Size
		if size, ok := sizes[e.SHA256]; ok {
			if size != e.Size {
				return nil, errors.New("inconsistent asset size")
			}
			continue
		}
		sizes[e.SHA256] = e.Size
		objects = append(objects, e.object)
	}
	if !routes[[2]string{"/", "html"}] {
		return nil, errors.New("missing launch page")
	}
	return objects, nil
}

func verify(raw []byte, public string) (envelope, descriptor, error) {
	return verifyTarget(raw, public, target)
}

func verifyTarget(raw []byte, public, platform string) (envelope, descriptor, error) {
	var env envelope
	var d descriptor
	pub, err := hex.DecodeString(public)
	if err != nil || len(pub) != 33 {
		return env, d, errors.New("missing or invalid SM2 release public key")
	}
	curve := sm2.P256()
	x, y := elliptic.UnmarshalCompressed(curve, pub)
	if x == nil || len(raw) > maxMetadata || json.Unmarshal(raw, &env) != nil ||
		!sm2.VerifyASN1WithSM2(&ecdsa.PublicKey{Curve: curve, X: x, Y: y}, nil, append([]byte(prefix), env.Signed...), env.Signature) {
		return env, d, errors.New("release signature check failed")
	}
	if json.Unmarshal(env.Signed, &d) != nil || !supported(platform) || d.Target != platform || d.Seq == 0 || d.Seq != env.Seq ||
		d.ExeVersion == 0 || !validHash(d.Exe.SHA256) || d.Exe.Size <= 0 || d.Exe.Size > maxEXE {
		return env, d, errors.New("invalid signed release descriptor")
	}
	return env, d, nil
}

func compress(body []byte) ([]byte, error) {
	var b bytes.Buffer
	w := gzip.NewWriter(&b)
	if _, err := w.Write(body); err != nil {
		return nil, err
	}
	if err := w.Close(); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

func unpack(body []byte, max int64) ([]byte, error) {
	r, err := gzip.NewReader(bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	defer r.Close()
	raw, err := io.ReadAll(io.LimitReader(r, max+1))
	if err != nil || int64(len(raw)) > max {
		return nil, errors.New("invalid or oversized compressed release object")
	}
	return raw, nil
}

func assetCipher(key []byte) (cipher.AEAD, error) {
	block, err := sm4.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

func objectName(seq uint64, hash string) string {
	return fmt.Sprintf("%d/%s.bin", seq, hash)
}
