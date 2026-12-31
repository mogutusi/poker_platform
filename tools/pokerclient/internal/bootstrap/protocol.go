// Package bootstrap handles a single authenticated launch. It never exposes the
// player key or boot secret to Wails. The service consumes each boot ID once.
package bootstrap

import (
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/emmansun/gmsm/ecdh"
	"github.com/emmansun/gmsm/padding"
	"github.com/emmansun/gmsm/sm2"
	"github.com/emmansun/gmsm/sm3"
	"github.com/emmansun/gmsm/sm4"
)

const OpenPath = "/client/bootstrap/v1/open"
const LoginPath = "/client/bootstrap/v1/login"

var ErrAuth = errors.New("启动认证或登录回包未通过校验")
var idPattern = regexp.MustCompile("^[0-9a-f]{32}$")
var SessionID = regexp.MustCompile("^[A-Za-z0-9_-]{22}$")

type Hello struct {
	Name  string `json:"name"`
	Nonce string `json:"nonce"`
	TS    int64  `json:"ts"`
	Point string `json:"point"`
	MAC   string `json:"mac"`
}

type Reply struct {
	ID        string `json:"boot_id"`
	Point     string `json:"point"`
	Signature string `json:"signature"`
	Frame     string `json:"frame"`
}

type Attempt struct {
	Hello   Hello
	private *ecdh.PrivateKey
}

type Session struct {
	id      string
	key     []byte
	Release json.RawMessage
	opened  time.Time
}

type Login struct {
	ID    string `json:"boot_id"`
	Frame string `json:"frame"`
}

type Timing struct {
	Absolute float64 `json:"absolute_exp"`
	Idle     int     `json:"idle_seconds"`
	Interval int     `json:"activity_interval_seconds"`
}

type Result struct {
	ID      string  `json:"boot_id"`
	SID     string  `json:"session_id"`
	Rotate  *bool   `json:"rotate"`
	Issued  float64 `json:"issued_at"`
	Confirm float64 `json:"confirm_by"`
	Exp     float64 `json:"exp"`
	Timing
}

func randomID() string {
	var b [16]byte
	rand.Read(b[:])
	return hex.EncodeToString(b[:])
}

func mac(key []byte, parts ...[]byte) []byte {
	m := hmac.New(sm3.New, key)
	for _, p := range parts {
		m.Write(p)
	}
	return m.Sum(nil)
}

func (h Hello) text() []byte {
	return []byte(fmt.Sprintf("poker/open/v1\n%s\n%s\n%d\n%s", h.Name, h.Nonce, h.TS, h.Point))
}

func (h Hello) transcript(r Reply) []byte {
	return fmt.Appendf(h.text(), "\nserver\n%s\n%s", r.ID, r.Point)
}

func Begin(name string, key []byte, now time.Time) (*Attempt, error) {
	if len(key) != 16 || len(name) == 0 || strings.ContainsAny(name, "\r\n\x00") {
		return nil, ErrAuth
	}
	priv, err := ecdh.P256().GenerateKey(rand.Reader)
	if err != nil {
		return nil, err
	}
	hello := Hello{name, randomID(), now.Unix(), hex.EncodeToString(priv.PublicKey().Bytes()), ""}
	hello.MAC = hex.EncodeToString(mac(key, hello.text()))
	return &Attempt{hello, priv}, nil
}

// Bind both ephemeral keys, the account, nonce, timestamp and boot ID. The
// independent SM2 signing key authenticates the server even to a player who
// shares knowledge of the PSK. Each direction has separate traffic keys.
func derive(priv *ecdh.PrivateKey, peer string, key, transcript []byte) ([]byte, error) {
	buf, err := hex.DecodeString(peer)
	if err != nil || len(buf) != 65 || len(key) != 16 {
		return nil, ErrAuth
	}
	pub, err := ecdh.P256().NewPublicKey(buf)
	if err != nil {
		return nil, ErrAuth
	}
	shared, err := priv.ECDH(pub)
	if err != nil {
		return nil, ErrAuth
	}
	defer clear(shared)
	digest := sm3.Sum(transcript)
	secret := mac(key, []byte("poker/boot/v1\x00"), digest[:], shared)
	return secret, nil
}

// Respond runs only in the server helper after Python's admission checks.
// The caller keeps root on the server and transmits only reply.
func Respond(h Hello, key []byte, signer *sm2.PrivateKey, metadata json.RawMessage) (reply Reply, root []byte, err error) {
	proof, e := hex.DecodeString(h.MAC)
	if e != nil || !idPattern.MatchString(h.Nonce) || !hmac.Equal(proof, mac(key, h.text())) {
		return Reply{}, nil, ErrAuth
	}
	priv, e := ecdh.P256().GenerateKey(rand.Reader)
	if e != nil {
		return Reply{}, nil, e
	}
	reply.ID = randomID()
	reply.Point = hex.EncodeToString(priv.PublicKey().Bytes())
	transcript := h.transcript(reply)
	root, e = derive(priv, h.Point, key, transcript)
	if e != nil {
		return Reply{}, nil, e
	}
	sig, e := signer.SignWithSM2(rand.Reader, nil, transcript)
	if e != nil {
		return Reply{}, nil, e
	}
	reply.Signature = hex.EncodeToString(sig)
	reply.Frame, e = seal(root, "open/response", map[string]any{"boot_id": reply.ID, "release": metadata})
	return reply, root, e
}

func (a *Attempt) Accept(r Reply, key, serverKey []byte, now time.Time) (*Session, error) {
	priv := a.private
	a.private = nil
	pub, e := sm2.NewPublicKey(serverKey)
	if priv == nil || e != nil || !idPattern.MatchString(r.ID) || now.Unix() < a.Hello.TS || now.Unix()-a.Hello.TS >= 90 {
		return nil, ErrAuth
	}
	transcript := a.Hello.transcript(r)
	sig, e := hex.DecodeString(r.Signature)
	if e != nil || !sm2.VerifyASN1WithSM2(pub, nil, transcript, sig) {
		return nil, ErrAuth
	}
	root, e := derive(priv, r.Point, key, transcript)
	if e != nil {
		return nil, e
	}
	var msg struct {
		ID      string          `json:"boot_id"`
		Release json.RawMessage `json:"release"`
	}
	if open(root, "open/response", r.Frame, &msg) != nil || msg.ID != r.ID || len(msg.Release) == 0 {
		clear(root)
		return nil, ErrAuth
	}
	return &Session{r.ID, root, msg.Release, now}, nil
}

func (s *Session) Close() {
	clear(s.key)
	clear(s.Release)
	s.key = nil
	s.Release = nil
}

func (s *Session) Request(password string) (Login, error) {
	if len(s.key) != 32 || password == "" || len(password) > 4096 || time.Since(s.opened) >= 90*time.Second {
		return Login{}, ErrAuth
	}
	body, e := seal(s.key, "login/request", map[string]string{"boot_id": s.id, "password": password})
	return Login{s.id, body}, e
}

func (s *Session) Finish(frame string, now time.Time) (Result, []byte, error) {
	defer s.Close()
	var msg Result
	utc := float64(now.UnixMilli()) / 1000
	if len(s.key) != 32 || open(s.key, "login/response", frame, &msg) != nil || msg.ID != s.id || msg.Rotate == nil ||
		!SessionID.MatchString(msg.SID) || msg.Issued < utc-90 || msg.Issued > utc+90 || msg.Confirm <= utc || msg.Confirm <= msg.Issued ||
		msg.Confirm > msg.Exp || msg.Idle < 1 || msg.Idle > 86400 || msg.Interval < 1 || msg.Interval >= msg.Idle ||
		msg.Exp > msg.Absolute || msg.Exp != msg.Issued+float64(msg.Idle) {
		return Result{}, nil, ErrAuth
	}
	return msg, mac(s.key, []byte("game/"+msg.SID)), nil
}

// Match app.auth.channel's seq=1 SM4-CBC + HMAC-SM3 envelope. Authenticate
// the complete IV and ciphertext before unpadding or parsing any JSON.
func keys(root []byte, label string) (cipher.Block, []byte) {
	enc := mac(root, []byte(label+"/enc"))
	defer clear(enc)
	block, err := sm4.NewCipher(enc[:16])
	if err != nil {
		panic(err)
	}
	return block, mac(root, []byte(label+"/mac"))
}
func seal(root []byte, label string, v any) (string, error) {
	data, e := json.Marshal(v)
	if e != nil {
		return "", e
	}
	defer clear(data)
	block, auth := keys(root, label)
	defer clear(auth)
	plain := padding.NewPKCS7Padding(16).Pad(append(binary.BigEndian.AppendUint64(nil, 1), data...))
	defer clear(plain)
	buf := make([]byte, 16+len(plain), 48+len(plain))
	rand.Read(buf[:16])
	cipher.NewCBCEncrypter(block, buf[:16]).CryptBlocks(buf[16:], plain)
	return hex.EncodeToString(append(buf, mac(auth, buf)...)), nil
}

func open(root []byte, label, frame string, v any) error {
	buf, e := hex.DecodeString(frame)
	if e != nil || len(buf) < 64 || len(buf)%16 != 0 {
		return ErrAuth
	}
	block, auth := keys(root, label)
	defer clear(auth)
	last := len(buf) - 32
	if !hmac.Equal(mac(auth, buf[:last]), buf[last:]) {
		return ErrAuth
	}
	data := buf[16:last]
	defer clear(data)
	cipher.NewCBCDecrypter(block, buf[:16]).CryptBlocks(data, data)
	plain, e := padding.NewPKCS7Padding(16).ConstantTimeUnpad(data)
	if e != nil || len(plain) < 8 || binary.BigEndian.Uint64(plain) != 1 || json.Unmarshal(plain[8:], v) != nil {
		return ErrAuth
	}
	return nil
}
