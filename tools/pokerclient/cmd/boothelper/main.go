// Server only. stdin/stdout are private pipes owned by the game service.
// stdout includes K_boot and must never be returned verbatim to HTTP.
package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"github.com/emmansun/gmsm/sm2"
	"io"
	"os"
	"poker_platform/tools/pokerclient/internal/bootstrap"
)

func check(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, "bootstrap helper failed")
		os.Exit(1)
	}
}
func main() {
	gen := flag.String("keygen", "", "create new server-only signing key file and print public key")
	flag.Parse()
	if *gen != "" {
		priv, err := sm2.GenerateKey(rand.Reader)
		check(err)
		file, err := os.OpenFile(*gen, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		check(err)
		_, err = file.Write(priv.D.FillBytes(make([]byte, 32)))
		check(err)
		check(file.Close())
		pk, err := sm2.PublicKeyToECDH(&priv.PublicKey)
		check(err)
		fmt.Println(hex.EncodeToString(pk.Bytes()))
		return
	}
	var req struct {
		bootstrap.Hello
		Key string `json:"key"`
	}
	check(json.NewDecoder(io.LimitReader(os.Stdin, 4096)).Decode(&req))
	key, err := hex.DecodeString(req.Key)
	check(err)
	defer clear(key)
	raw, err := os.ReadFile(os.Getenv("POKER_BOOTSTRAP_KEY"))
	check(err)
	signer, err := sm2.NewPrivateKey(raw)
	check(err)
	clear(raw)
	var metadata json.RawMessage
	if path := os.Getenv("POKER_BOOTSTRAP_RELEASE"); path != "" {
		metadata, err = os.ReadFile(path)
		check(err)
	}
	reply, root, err := bootstrap.Respond(req.Hello, key, signer, metadata)
	check(err)
	defer clear(root)
	check(json.NewEncoder(os.Stdout).Encode(map[string]any{"boot_id": reply.ID, "boot": hex.EncodeToString(root), "reply": reply}))
}
