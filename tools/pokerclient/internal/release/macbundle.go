package release

import (
	"errors"
	"os"
	"path/filepath"

	"poker_platform/tools/pokerclient/mac"
)

// Only install metadata next to a verified, staged PokerVerify binary. The
// plist is built into this client, never supplied by the download server.
func writeMacBundle(program string, version uint64) error {
	macos := filepath.Dir(program)
	contents := filepath.Dir(macos)
	app := filepath.Dir(contents)
	if version == 0 || !filepath.IsAbs(program) || filepath.Ext(app) != ".app" ||
		filepath.Base(contents) != "Contents" || filepath.Base(macos) != "MacOS" ||
		filepath.Base(program) != "PokerVerify" {
		return errors.New("invalid macOS application layout")
	}
	for _, dir := range []string{app, contents, macos} {
		if st, err := os.Lstat(dir); err != nil || !st.IsDir() {
			return errors.New("invalid macOS application directory")
		}
	}
	if st, err := os.Lstat(program); err != nil || !st.Mode().IsRegular() {
		return errors.New("missing macOS program")
	}
	return atomicWrite(filepath.Join(contents, "Info.plist"), mac.Info(version), 0644)
}
