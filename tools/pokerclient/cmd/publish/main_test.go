package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestReleaseKeyIsExclusiveAndReadable(t *testing.T) {
	name := filepath.Join(t.TempDir(), "publisher.pem")
	if err := generate(name); err != nil {
		t.Fatal(err)
	}
	key, err := load(name)
	if err != nil || key == nil {
		t.Fatal("generated key cannot be read", err)
	}
	if err := generate(name); err == nil {
		t.Fatal("overwrote existing release key")
	}
	again, err := load(name)
	if err != nil || !key.Equal(again) {
		t.Fatal("release key changed")
	}
	raw, err := os.ReadFile(name)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(name, bytes.Repeat(raw, 2), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := load(name); err == nil {
		t.Fatal("accepted ambiguous signing key")
	}
}
