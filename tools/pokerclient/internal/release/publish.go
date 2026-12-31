package release

import (
	"bytes"
	"crypto/rand"
	"debug/pe"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/emmansun/gmsm/sm2"
)

func checkEXE(body []byte) error {
	f, err := pe.NewFile(bytes.NewReader(body))
	if err != nil {
		return errors.New("invalid Windows executable")
	}
	defer f.Close()
	if _, ok := f.OptionalHeader.(*pe.OptionalHeader64); !ok || f.FileHeader.Machine != pe.IMAGE_FILE_MACHINE_AMD64 ||
		f.Characteristics&pe.IMAGE_FILE_EXECUTABLE_IMAGE == 0 || f.Characteristics&pe.IMAGE_FILE_DLL != 0 {
		return errors.New("expected Windows amd64 EXE")
	}
	return nil
}

func boundedRead(filename string, max int64) ([]byte, error) {
	f, err := os.Open(filename)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, max+1))
	if err != nil {
		return nil, err
	}
	if int64(len(b)) > max {
		return nil, fmt.Errorf("%s exceeds size limit", filename)
	}
	return b, nil
}

// Publish writes a new output directory. Serve *only* public/ under
// /client/releases/. metadata.json includes the per-release SM4-GCM key.
func Publish(priv *sm2.PrivateKey, seq, exeVersion uint64, bundle, exe, out string) error {
	return PublishTarget(priv, target, seq, exeVersion, bundle, exe, out)
}

func PublishTarget(priv *sm2.PrivateKey, platform string, seq, exeVersion uint64, bundle, exe, out string) error {
	if !supported(platform) || priv == nil || seq == 0 || exeVersion == 0 || out == "" {
		return errors.New("missing release parameters")
	}
	raw, err := boundedRead(filepath.Join(bundle, "login.json"), maxManifest)
	if err != nil {
		return err
	}
	objects, err := parseUI(raw)
	if err != nil {
		return err
	}
	program, err := boundedRead(exe, maxEXE)
	if err != nil {
		return err
	}
	if err := checkProgram(platform, program); err != nil {
		return err
	}
	zipped, err := compress(raw)
	if err != nil {
		return err
	}
	d := descriptor{Target: platform, Seq: seq, ExeVersion: exeVersion, Exe: object{digest(program), int64(len(program))}, Manifest: zipped}
	env := envelope{Seq: seq, Key: make([]byte, 16)}
	if _, err := rand.Read(env.Key); err != nil {
		return err
	}
	aead, err := assetCipher(env.Key)
	if err != nil {
		return err
	}
	env.Signed, err = json.Marshal(d)
	if err != nil {
		return err
	}
	env.Signature, err = sm2.SignASN1(rand.Reader, priv, append([]byte(prefix), env.Signed...), sm2.DefaultSM2SignerOpts)
	if err != nil {
		return err
	}
	metadata, err := json.Marshal(env)
	if err != nil || len(metadata) > maxMetadata {
		return errors.New("release metadata too large")
	}

	// The private output is never mixed with static files nor partially published.
	if _, err := os.Lstat(out); !os.IsNotExist(err) {
		return fmt.Errorf("output directory must be new: %s", out)
	}
	if err := os.MkdirAll(filepath.Dir(out), 0700); err != nil {
		return err
	}
	stage, err := os.MkdirTemp(filepath.Dir(out), ".publishing-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	pub := filepath.Join(stage, "public")
	if err := os.MkdirAll(filepath.Join(pub, fmt.Sprint(seq)), 0755); err != nil {
		return err
	}
	write := func(obj object, plain []byte) error {
		if !obj.valid(plain) {
			return fmt.Errorf("incorrect content for %s", obj.SHA256)
		}
		compressed, err := compress(plain)
		if err != nil {
			return err
		}
		name := downloadName(platform, seq, obj.SHA256)
		nonce := make([]byte, aead.NonceSize())
		if _, err := rand.Read(nonce); err != nil {
			return err
		}
		ciphertext := aead.Seal(nonce, nonce, compressed, []byte(name))
		return os.WriteFile(filepath.Join(pub, filepath.FromSlash(name)), ciphertext, 0644)
	}
	for _, obj := range objects {
		b, err := boundedRead(filepath.Join(bundle, obj.SHA256), obj.Size)
		if err != nil {
			return err
		}
		if err = write(obj, b); err != nil {
			return err
		}
	}
	if err := write(d.Exe, program); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(stage, "metadata.json"), metadata, 0600); err != nil {
		return err
	}
	return os.Rename(stage, out)
}
