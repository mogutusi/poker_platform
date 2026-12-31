package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/coder/websocket"
)

// The WebView controls neither the destination nor the login endpoints.
// All game frames, including the reconnect proof, remain opaque to Go.
type transport struct {
	site    string
	http    *http.Client
	emit    func(notice)
	mu      sync.Mutex
	sid     string
	current *stream
}
type stream struct {
	generation string
	conn       *websocket.Conn
	cancel     context.CancelFunc
}
type notice struct {
	Generation string `json:"generation"`
	Frame      string `json:"frame,omitempty"`
	Code       int    `json:"code,omitempty"`
}
type response struct {
	Status int    `json:"status"`
	Body   string `json:"body"`
}

func newTransport(site string, emit func(notice)) *transport {
	return &transport{site: site, emit: emit, http: &http.Client{
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

func (t *transport) post(ctx context.Context, path string, raw []byte, maxBytes int64) (response, int, error) {
	req, err := http.NewRequestWithContext(ctx, "POST", t.site+path, bytes.NewReader(raw))
	if err != nil {
		return response{}, 0, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Origin", t.site)
	res, err := t.http.Do(req)
	if err != nil {
		return response{}, 0, err
	}
	defer res.Body.Close()
	if res.StatusCode >= 300 && res.StatusCode < 400 {
		return response{}, 0, errors.New("redirect refused")
	}
	wait, _ := strconv.Atoi(res.Header.Get("Retry-After"))
	data, err := io.ReadAll(io.LimitReader(res.Body, maxBytes+1))
	if err != nil || int64(len(data)) > maxBytes {
		return response{}, 0, errors.New("bad response")
	}
	return response{res.StatusCode, string(data)}, wait, nil
}

func gamePath(path string) bool {
	switch path {
	case "/user/logout", "/user/renew", "/user/me", "/user/nickname", "/user/password",
		"/media/library", "/media/upload", "/media/clear-avatar", "/media/delete", "/media/read", "/media/favorite",
		"/lobby/rooms", "/hands", "/leaderboard", "/leaderboard/stats", "/leaderboard/credits", "/stats/me",
		"/admin/requests", "/admin/grants", "/admin/grant", "/admin/resolve", "/admin/players", "/admin/withdrawals", "/admin/withdrawal",
		"/chips/mine", "/chips/request", "/chips/cancel", "/chips/wallet", "/chips/withdraw", "/chips/confirm":
		return true
	}
	return false
}

func (c *Client) Post(path, body string) response {
	t := c.remote
	t.mu.Lock()
	sid := t.sid
	t.mu.Unlock()
	var msg struct {
		SID   string `json:"sid"`
		Frame string `json:"frame"`
	}
	if sid == "" || !gamePath(path) || len(body) > 4<<20 || json.Unmarshal([]byte(body), &msg) != nil || msg.SID != sid ||
		len(msg.Frame) < 128 || len(msg.Frame)%32 != 0 || !hexString.MatchString(msg.Frame) {
		return response{403, ""}
	}
	// Re-encode only the allowed fields so extra caller-supplied data cannot escape.
	payload, _ := json.Marshal(msg)
	ctx, cancel := context.WithTimeout(context.Background(), 55*time.Second)
	defer cancel()
	r, _, err := t.post(ctx, path, payload, 4<<20)
	if err != nil {
		return response{502, ""}
	}
	if r.Status == 200 && path == "/user/logout" {
		t.mu.Lock()
		if t.sid == sid {
			t.resetLocked("")
		}
		t.mu.Unlock()
	}
	return r
}

var hexString = regexp.MustCompile("^[a-f0-9A-F]+$")

func (t *transport) resetLocked(sid string) {
	t.sid = sid
	if old := t.current; old != nil {
		t.current = nil
		old.cancel()
		if old.conn != nil {
			go old.conn.CloseNow()
		}
	}
}
func (t *transport) bind(sid string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.resetLocked(sid)
}

func (c *Client) Connect(generation string) bool {
	if len(generation) != 32 {
		return false
	}
	if _, err := hex.DecodeString(generation); err != nil {
		return false
	}
	t := c.remote
	t.mu.Lock()
	sid := t.sid
	if sid == "" {
		t.mu.Unlock()
		return false
	}
	t.resetLocked(sid)
	dial, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	s := &stream{generation: generation, cancel: cancel}
	t.current = s
	t.mu.Unlock()
	defer cancel()
	url := "ws" + strings.TrimPrefix(t.site, "http") + "/ws?sid=" + sid
	conn, _, err := websocket.Dial(dial, url, &websocket.DialOptions{
		HTTPClient: t.http, HTTPHeader: http.Header{"Origin": []string{t.site}},
	})
	t.mu.Lock()
	defer t.mu.Unlock()
	if err != nil || t.current != s {
		if t.current == s {
			t.current = nil
		}
		if conn != nil {
			go conn.CloseNow()
		}
		return false
	}
	conn.SetReadLimit(1 << 20)
	s.conn = conn
	go t.read(s)
	return true
}

func (t *transport) read(s *stream) {
	defer s.conn.CloseNow()
	for {
		kind, data, err := s.conn.Read(context.Background())
		t.mu.Lock()
		if s != t.current {
			t.mu.Unlock()
			return
		}
		if err != nil || kind != websocket.MessageBinary {
			code := int(websocket.CloseStatus(err))
			if code < 0 {
				code = 1006
			}
			t.current = nil
			if code == 4401 || code == 4409 || code == 4400 {
				t.sid = ""
			}
			t.mu.Unlock()
			t.emit(notice{Generation: s.generation, Code: code})
			return
		}
		t.mu.Unlock()
		t.emit(notice{Generation: s.generation, Frame: base64.StdEncoding.EncodeToString(data)})
	}
}
func (c *Client) Send(generation, frame string) bool {
	t := c.remote
	t.mu.Lock()
	s := t.current
	ready := s != nil && s.conn != nil && s.generation == generation
	t.mu.Unlock()
	if !ready || len(frame) > 2<<20 {
		return false
	}
	data, err := base64.StdEncoding.DecodeString(frame)
	if err != nil || len(data) > 1<<20 || (len(data) != 48 && (len(data) < 64 || len(data)%16 != 0)) {
		return false
	}
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	return s.conn.Write(ctx, websocket.MessageBinary, data) == nil
}

func (c *Client) Disconnect(generation string, code int) {
	t := c.remote
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.current != nil && t.current.generation == generation {
		t.resetLocked(t.sid)
	}
}
