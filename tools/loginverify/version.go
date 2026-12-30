package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"time"

	"poker_platform/tools/loginverify/internal/version"
)

// Only the public verification key is shipped. No key or update URL comes from the site.
const releaseVersionKey = "0a1dc486b52a13a06307650774e6c7b4232a393f98875eaa3fc7de4476a1fa98"

var (
	errVersionSignature = errors.New("版本回复未通过签名核验，请检查服务器地址和网络后重试")
	errVersionMismatch  = errors.New("内置前端与服务器版本不同，请从项目 GitHub 的 develop 分支下载最新完整启动器")
)

func checkFrontendVersion(ctx context.Context, base *url.URL, m *Manifest, publicKey ed25519.PublicKey) error {
	var challenge [32]byte
	if _, err := rand.Read(challenge[:]); err != nil {
		return errors.New("无法生成版本核对请求，请重试")
	}
	nonce := hex.EncodeToString(challenge[:])
	target := base.JoinPath("client", "version")
	target.RawQuery = "nonce=" + nonce
	client := &http.Client{Timeout: 15 * time.Second}
	raw, err := manifestDownload(ctx, client, target.String(), false, 2048, false)
	if err != nil {
		return fmt.Errorf("无法核对前端版本，请检查网络和游戏服务器地址后重试。%w", err)
	}
	return verifyVersionReply(raw, nonce, m, publicKey)
}

func verifyVersionReply(raw []byte, nonce string, m *Manifest, publicKey ed25519.PublicKey) error {
	d := json.NewDecoder(bytes.NewReader(raw))
	var reply version.Reply
	if !manifestObject(d, map[string]any{
		"nonce": &reply.Nonce, "build": &reply.Build,
		"login_sha256": &reply.LoginSHA256, "signature": &reply.Signature,
	}) || reply.Nonce != nonce || !manifestDigest.MatchString(reply.Nonce) ||
		!manifestBuild.MatchString(reply.Build) || !manifestDigest.MatchString(reply.LoginSHA256) {
		return errVersionSignature
	}
	if _, err := d.Token(); err != io.EOF {
		return errVersionSignature
	}
	sig, err := hex.DecodeString(reply.Signature)
	if err != nil || len(publicKey) != ed25519.PublicKeySize ||
		!ed25519.Verify(publicKey, version.Message(nonce, reply.Build, reply.LoginSHA256), sig) {
		return errVersionSignature
	}
	// The verified login HTML includes a digest of the build and all other assets.
	for _, e := range m.Entries {
		if e.Path == "/" && e.Type == "html" && e.SHA256 == reply.LoginSHA256 && m.Build == reply.Build {
			return nil
		}
	}
	return errVersionMismatch
}
