// Command publish creates signed client releases for the authenticated
// bootstrap service. Only the contents of out/public may be hosted statically.
package main

import (
	"bytes"
	"crypto/elliptic"
	"crypto/rand"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"os"

	"github.com/emmansun/gmsm/sm2"
	"github.com/emmansun/gmsm/smx509"
	"poker_platform/tools/pokerclient/internal/release"
)

func generate(file string) error {
	k, err := sm2.GenerateKey(rand.Reader)
	if err != nil {
		return err
	}
	der, err := smx509.MarshalPKCS8PrivateKey(k)
	if err != nil {
		return err
	}
	defer clear(der)
	f, err := os.OpenFile(file, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	if err := pem.Encode(f, &pem.Block{Type: "PRIVATE KEY", Bytes: der}); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	fmt.Printf("%x\n", elliptic.MarshalCompressed(k.Curve, k.X, k.Y))
	return nil
}

func load(file string) (*sm2.PrivateKey, error) {
	raw, err := os.ReadFile(file)
	if err != nil {
		return nil, err
	}
	defer clear(raw)
	b, rest := pem.Decode(raw)
	if b == nil || b.Type != "PRIVATE KEY" || len(bytes.TrimSpace(rest)) > 0 {
		return nil, errors.New("expected one PKCS#8 PRIVATE KEY block")
	}
	defer clear(b.Bytes)
	parsed, err := smx509.ParsePKCS8PrivateKey(b.Bytes)
	if err != nil {
		return nil, err
	}
	key, ok := parsed.(*sm2.PrivateKey)
	if !ok {
		return nil, errors.New("expected SM2 release key")
	}
	return key, nil
}

func run() error {
	key := flag.String("key", "", "private SM2 PKCS#8 PEM outside the public or repository directory")
	gen := flag.Bool("keygen", false, "create a new private key at -key and print its compressed public key")
	bundle := flag.String("bundle", "bundle", "directory containing login.json and SHA-256 objects")
	target := flag.String("target", "windows-amd64", "signed GOOS-GOARCH release target")
	exe := flag.String("exe", "", "complete Windows executable, Mac Mach-O or Android APK")
	ver := flag.Uint64("exe-version", 0, "EXE build number embedded in the target program")
	seq := flag.Uint64("seq", 0, "monotonic release sequence")
	out := flag.String("out", "", "fresh directory for private metadata.json and static public/")
	flag.Parse()
	if *key == "" || flag.NArg() != 0 {
		return errors.New("use -key <private.pem> and named flags")
	}
	if *gen {
		return generate(*key)
	}
	if *exe == "" || *seq == 0 || *ver == 0 || *out == "" {
		return errors.New("-exe, -exe-version, -seq and -out are required")
	}
	priv, err := load(*key)
	if err != nil {
		return err
	}
	return release.PublishTarget(priv, *target, *seq, *ver, *bundle, *exe, *out)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
