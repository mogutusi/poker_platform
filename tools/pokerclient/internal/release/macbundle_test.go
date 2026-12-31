package release

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestWriteMacBundle(t *testing.T) {
	root := t.TempDir()
	contents := filepath.Join(root, "Poker-5.app", "Contents")
	program := filepath.Join(contents, "MacOS", "PokerVerify")
	if err := os.MkdirAll(filepath.Dir(program), 0700); err != nil {
		t.Fatal(err)
	}
	if writeMacBundle(program, 5) == nil {
		t.Fatal("created metadata before staging the program")
	}
	if err := os.WriteFile(program, []byte("binary"), 0700); err != nil {
		t.Fatal(err)
	}
	if writeMacBundle(program, 0) == nil || writeMacBundle(filepath.Join(root, "PokerVerify"), 5) == nil {
		t.Fatal("accepted invalid version or layout")
	}
	plist := filepath.Join(contents, "Info.plist")
	for _, version := range []uint64{4, 5} {
		if err := writeMacBundle(program, version); err != nil {
			t.Fatal(err)
		}
	}
	raw, err := os.ReadFile(plist)
	if err != nil || !bytes.Contains(raw, []byte("<key>CFBundleVersion</key><string>5</string>")) ||
		!bytes.Contains(raw, []byte("<key>CFBundleExecutable</key><string>PokerVerify</string>")) ||
		bytes.Contains(raw, []byte("@VERSION@")) {
		t.Fatalf("invalid Info.plist after update (%v)", err)
	}
	got, err := os.ReadFile(program)
	if err != nil || string(got) != "binary" {
		t.Fatal("metadata install changed program")
	}
}
