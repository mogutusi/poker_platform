package release

import (
	"archive/zip"
	"bytes"
	"debug/macho"
	"encoding/json"
	"errors"
	"path/filepath"
)

func (c *Client) platform() string {
	if c.Target == "" {
		return target
	}
	return c.Target
}

func isAndroid(platform string) bool {
	return platform == "android-arm64" || platform == "android-amd64"
}

func supported(platform string) bool {
	return platform == target || platform == "darwin-amd64" || platform == "darwin-arm64" || isAndroid(platform)
}

// Windows v1–v5 read the original top-level envelope and ignore platforms.
// Do not persist this container: it includes all release decryption keys.
// The caller MUST verify the selected envelope against the compiled target.
func selectRelease(raw []byte, platform string) ([]byte, error) {
	if len(raw) > maxMetadata || !supported(platform) {
		return nil, errors.New("invalid release catalog")
	}
	if platform == target {
		return raw, nil
	}
	var catalog struct {
		Platforms map[string]json.RawMessage `json:"platforms"`
	}
	if json.Unmarshal(raw, &catalog) != nil {
		return nil, errors.New("invalid platform catalog")
	}
	if catalog.Platforms == nil {
		return raw, nil
	} // single-target packaging and isolated tests
	entry, ok := catalog.Platforms[platform]
	if !ok {
		return nil, errors.New("missing platform release")
	}
	return entry, nil
}

// Each target has an independent asset key. Give even identical UI objects
// distinct names within a sequence, retaining the existing edge route.
func downloadName(platform string, seq uint64, hash string) string {
	if platform != target {
		hash = digest([]byte(platform + "\x00" + hash))
	}
	return objectName(seq, hash)
}

func checkProgram(platform string, body []byte) error {
	switch platform {
	case target:
		return checkEXE(body)
	case "darwin-arm64", "darwin-amd64":
		want := macho.CpuArm64
		if platform == "darwin-amd64" {
			want = macho.CpuAmd64
		}
		f, err := macho.NewFile(bytes.NewReader(body))
		if err == nil {
			defer f.Close()
			if f.Type == macho.TypeExec && f.Cpu == want && f.Magic == macho.Magic64 {
				return nil
			}
		}
	case "android-arm64", "android-amd64":
		abi := "arm64-v8a"
		if platform == "android-amd64" {
			abi = "x86_64"
		}
		z, err := zip.NewReader(bytes.NewReader(body), int64(len(body)))
		if err == nil {
			// The native installer also checks package name, versionCode and signer.
			need := map[string]int{"AndroidManifest.xml": 1, "classes.dex": 1, "lib/" + abi + "/libwails.so": 1}
			for _, e := range z.File {
				if _, ok := need[e.Name]; ok && e.UncompressedSize64 > 0 {
					need[e.Name]--
				}
			}
			for _, missing := range need {
				if missing != 0 {
					return errors.New("invalid APK entries")
				}
			}
			return nil
		}
	}
	return errors.New("unexpected program format or architecture")
}

// Install rechecks the signed receipt and bytes on every confirmation.
// Android owns commit and cancellation. A successful OS install starts with
// the new APK's embedded seed, never by dispatching a downloaded executable.
func (c *Client) Install() error {
	next := c.next.Load()
	if !isAndroid(c.platform()) || c.Installer == nil || next == nil || !next.trial {
		return errors.New("no Android update pending")
	}
	raw, err := boundedRead(filepath.Join(c.Dir, "trial-"+next.receiptHash+".json"), maxMetadata)
	if err != nil || digest(raw) != next.receiptHash {
		return errors.New("invalid Android trial receipt")
	}
	_, d, err := verifyTarget(raw, c.PublicKey, c.platform())
	if err != nil || d.ExeVersion <= c.ExeVersion || d.Seq <= c.SeedSeq {
		return errors.New("invalid Android upgrade")
	}
	active, err := c.receipt()
	if err != nil {
		return err
	}
	if err = c.newer(active, d); err != nil {
		return err
	}
	if _, err = verifiedProgram(c.binary(d), d); err != nil {
		return err
	}
	return c.Installer(c.binary(d))
}
