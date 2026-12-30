// Package version defines the signed frontend identity shared by the launcher and version service.
package version

type Reply struct {
	Nonce       string `json:"nonce"`
	Build       string `json:"build"`
	LoginSHA256 string `json:"login_sha256"`
	Signature   string `json:"signature"`
}

// Message uses newline-delimited ASCII fields. Both peers validate field formats.
func Message(nonce, build, loginSHA256 string) []byte {
	return []byte("poker-frontend-version-v1\n" + nonce + "\n" + build + "\n" + loginSHA256 + "\n")
}
