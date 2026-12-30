package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path"
	"regexp"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const (
	manifestOrigin      = "https://raw.githubusercontent.com/mogutusi/poker_platform/"
	DefaultManifestURL  = "https://api.github.com/repos/mogutusi/poker_platform/contents/integrity/login.json?ref=develop"
	maxManifestBytes    = 2 << 20
	maxManifestEntries  = 4096
	maxManifestTotal    = 128 << 20
	maxManifestLifetime = 90 * 24 * time.Hour
	maxDownloadTime     = 30 * time.Second
)

type Entry struct {
	Path   string `json:"path"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
	Type   string `json:"type"`
}

type Manifest struct {
	Version   int       `json:"version"`
	Build     string    `json:"build"`
	IssuedAt  time.Time `json:"issued_at"`
	ExpiresAt time.Time `json:"expires_at"`
	Entries   []Entry   `json:"entries"`
}

var (
	manifestRef        = regexp.MustCompile("^(develop|[0-9a-f]{40})/integrity/login[.]json$")
	manifestBuild      = regexp.MustCompile("^[a-zA-Z0-9_-][a-zA-Z0-9._+-]{0,127}$")
	manifestDigest     = regexp.MustCompile("^[0-9a-f]{64}$")
	manifestUTC        = regexp.MustCompile("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,9})?(Z|[+]00:00)$")
	errManifestFormat  = errors.New("核对清单格式有误，请使用完整的官方 JSON 文件")
	errManifestExpired = errors.New("清单已过期，请获取最新清单并核对电脑时间")
	errReleaseMismatch = errors.New("资源与受信清单不一致，已停止加载，请核对发布版本")
	errManifestLimit   = errors.New("核对清单超过安全上限，请核实版本或更新工具")
)

func loadManifest(ctx context.Context, source string, now time.Time) (*Manifest, error) {
	if ctx.Err() != nil {
		return nil, manifestRequestError(ctx)
	}
	var raw []byte
	var err error
	if source == DefaultManifestURL || (strings.HasPrefix(source, manifestOrigin) && manifestRef.MatchString(source[len(manifestOrigin):])) {
		// 完整匹配原始地址，拒绝端口、用户信息、查询、转义、跳转以及其他仓库或分支。
		raw, err = manifestDownload(ctx, http.DefaultClient, source, false, maxManifestBytes, false)
	} else {
		if source == "" || strings.Contains(source, "://") || strings.HasPrefix(source, "//") ||
			strings.HasPrefix(source, "\\\\") || strings.ContainsAny(source, "\x00\r\n") ||
			(strings.Contains(source, ":") && !manifestDrivePath(source)) {
			return nil, errors.New("请选择本地清单，或使用官方 develop 分支或完整提交号的 GitHub 清单地址")
		}
		raw, err = readLocalManifest(source)
	}
	if err != nil {
		return nil, err
	}
	if ctx.Err() != nil {
		return nil, manifestRequestError(ctx)
	}
	return parseManifest(raw, now.UTC())
}

func manifestDrivePath(source string) bool {
	return len(source) >= 3 && source[1] == ':' && (source[2] == '/' || source[2] == '\\') &&
		((source[0] >= 'A' && source[0] <= 'Z') || (source[0] >= 'a' && source[0] <= 'z')) &&
		!strings.Contains(source[2:], ":")
}

func readLocalManifest(source string) ([]byte, error) {
	info, err := os.Stat(source)
	if err != nil || !info.Mode().IsRegular() {
		return nil, errors.New("找不到可读取的本地核对清单，请检查文件路径")
	}
	if info.Size() > maxManifestBytes {
		return nil, errManifestLimit
	}
	f, err := os.Open(source)
	if err != nil {
		return nil, errors.New("无法打开核对清单，请检查文件权限")
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, maxManifestBytes+1))
	if err != nil {
		return nil, errors.New("无法读取完整的本地核对清单")
	}
	if len(data) > maxManifestBytes {
		return nil, errManifestLimit
	}
	return data, nil
}

// 使用精确的 JSON 字段名，拒绝缺项、空值、重复字段和大小写别名。
// 标准库直接解码到 struct 时会接受重名键，并让后一个值覆盖前一个。
func manifestObject(d *json.Decoder, fields map[string]any) bool {
	tok, err := d.Token()
	if err != nil || tok != json.Delim('{') {
		return false
	}
	for d.More() {
		tok, err := d.Token()
		key, ok := tok.(string)
		dest, known := fields[key]
		if err != nil || !ok || !known || d.Decode(dest) != nil {
			return false
		}
		delete(fields, key)
	}
	end, err := d.Token()
	return len(fields) == 0 && err == nil && end == json.Delim('}')
}

func parseManifest(raw []byte, now time.Time) (*Manifest, error) {
	if len(raw) > maxManifestBytes {
		return nil, errManifestLimit
	}
	if !utf8.Valid(raw) {
		return nil, errManifestFormat
	}
	// 先按版本选择完整的必填字段，再严格解析；v2 不允许夹带 v1 的过期时间。
	var header struct {
		Version int `json:"version"`
	}
	if json.Unmarshal(raw, &header) != nil || (header.Version != 1 && header.Version != 2) {
		return nil, errManifestFormat
	}
	var m Manifest
	var issued, expires string
	var entries json.RawMessage
	fields := map[string]any{
		"version": &m.Version, "build": &m.Build, "issued_at": &issued, "entries": &entries,
	}
	if header.Version == 1 {
		fields["expires_at"] = &expires
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	if !manifestObject(d, fields) || m.Version != header.Version || !manifestBuild.MatchString(m.Build) {
		return nil, errManifestFormat
	}
	beg, err := time.Parse(time.RFC3339Nano, issued)
	if err != nil || !manifestUTC.MatchString(issued) {
		return nil, errManifestFormat
	}
	m.IssuedAt = beg.UTC()
	if m.Version == 1 {
		end, err := time.Parse(time.RFC3339Nano, expires)
		if err != nil || !manifestUTC.MatchString(expires) || !end.After(beg) || end.Sub(beg) > maxManifestLifetime {
			return nil, errors.New("清单有效期不合法，需要 UTC 时间且有效期不超过 90 天")
		}
		m.ExpiresAt = end.UTC()
		if now.Before(m.IssuedAt) {
			return nil, errors.New("清单尚未生效，请核对电脑时间")
		}
		if !now.Before(m.ExpiresAt) {
			return nil, errManifestExpired
		}
	}
	d = json.NewDecoder(bytes.NewReader(entries))
	if tok, err := d.Token(); err != nil || tok != json.Delim('[') {
		return nil, errManifestFormat
	}
	seen := make(map[[2]string]bool)
	var total int64
	for d.More() {
		if len(m.Entries) >= maxManifestEntries {
			return nil, errManifestLimit
		}
		var entry Entry
		if !manifestObject(d, map[string]any{
			"path": &entry.Path, "type": &entry.Type, "size": &entry.Size, "sha256": &entry.SHA256,
		}) || !validManifestEntry(entry) {
			return nil, fmt.Errorf("清单第 %d 项的路径、类型、大小或摘要有误", len(m.Entries)+1)
		}
		if entry.Size > maxManifestTotal-total {
			return nil, errManifestLimit
		}
		total += entry.Size
		key := [2]string{entry.Path, entry.Type}
		if seen[key] {
			return nil, errors.New("清单包含重复的页面或资源")
		}
		seen[key] = true
		m.Entries = append(m.Entries, entry)
	}
	if tok, err := d.Token(); err != nil || tok != json.Delim(']') {
		return nil, errManifestFormat
	}
	if !seen[[2]string{"/", "html"}] {
		return nil, errors.New("清单缺少登录首页")
	}
	for _, entry := range m.Entries {
		if entry.Type == "rsc" && !seen[[2]string{entry.Path, "html"}] {
			return nil, errors.New("清单中的页面数据缺少对应的 HTML 页面")
		}
	}
	return &m, nil
}

func validManifestEntry(e Entry) bool {
	if e.Size <= 0 || e.Size > maxManifestTotal || !manifestDigest.MatchString(e.SHA256) {
		return false
	}
	// 清单使用已解码的绝对路径。URL 的转义仅在发出请求时由 net/url 进行一次。
	p := e.Path
	if !strings.HasPrefix(p, "/") || len(p) > 4096 || path.Clean(p) != p ||
		!utf8.ValidString(p) || strings.ContainsAny(p, "\\%?#:\"<>|*\uFFFD") {
		return false
	}
	for _, r := range p {
		if !unicode.IsPrint(r) {
			return false
		}
	}
	if p == "/" {
		return e.Type == "html" || e.Type == "rsc"
	}
	for _, part := range strings.Split(p[1:], "/") {
		if strings.TrimSpace(part) != part || strings.HasSuffix(part, ".") {
			return false
		}
	}
	top, _, _ := strings.Cut(p[1:], "/")
	switch top {
	case "api", "admin", "ws", "user", "media", "chips", "health":
		return false
	case "_next":
		if !strings.HasPrefix(p, "/_next/static/") || e.Type != "asset" {
			return false
		}
	}
	switch e.Type {
	case "html", "rsc":
		return path.Ext(p) == ""
	case "asset":
		switch strings.ToLower(path.Ext(p)) {
		case ".js", ".mjs", ".css", ".woff2", ".woff", ".ttf", ".png", ".webp", ".jpg", ".jpeg",
			".ico", ".avif", ".gif", ".mp3":
			return true
		}
	}
	return false
}

func fetchVerified(ctx context.Context, client *http.Client, base *url.URL, e Entry) ([]byte, error) {
	if !validManifestEntry(e) {
		return nil, errors.New("核对清单中的资源无效")
	}
	if base == nil || (base.Scheme != "http" && base.Scheme != "https") || base.Hostname() == "" ||
		base.User != nil || base.Opaque != "" || base.RawPath != "" || base.ForceQuery ||
		base.RawQuery != "" || base.Fragment != "" || (base.Path != "" && base.Path != "/") {
		return nil, errors.New("请填写仅包含协议、主机和端口的服务地址")
	}
	target := url.URL{Scheme: base.Scheme, Host: base.Host, Path: e.Path}
	data, err := manifestDownload(ctx, client, target.String(), e.Type == "rsc", e.Size, true)
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != e.SHA256 {
		return nil, errReleaseMismatch
	}
	return data, nil
}

func manifestRequestError(ctx context.Context) error {
	if errors.Is(ctx.Err(), context.Canceled) {
		return errors.New("下载已取消")
	}
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return errors.New("下载超时，请稍后重试")
	}
	return errors.New("无法完整下载核对文件，请检查网络和服务地址")
}

func manifestDownload(ctx context.Context, client *http.Client, target string, rsc bool, size int64, exact bool) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, maxDownloadTime)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return nil, errors.New("下载地址无效")
	}
	req.Header.Set("Accept-Encoding", "identity")
	if target == DefaultManifestURL {
		req.Header.Set("Accept", "application/vnd.github.raw+json")
	}
	req.Header.Set("Cache-Control", "no-cache")
	if rsc {
		req.Header.Set("RSC", "1")
	}
	if client == nil {
		client = http.DefaultClient
	}
	local := *client
	local.Jar = nil
	local.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	resp, err := local.Do(req)
	if err != nil {
		return nil, manifestRequestError(ctx)
	}
	defer resp.Body.Close()
	switch {
	case resp.StatusCode >= 300 && resp.StatusCode < 400:
		return nil, errors.New("下载地址要求跳转，已拒绝跟随")
	case resp.StatusCode != http.StatusOK:
		return nil, fmt.Errorf("下载失败，服务器返回 HTTP %d", resp.StatusCode)
	case resp.Uncompressed:
		return nil, errors.New("下载内容发生了额外压缩，请核对服务配置")
	}
	for _, coding := range resp.Header.Values("Content-Encoding") {
		if !strings.EqualFold(strings.TrimSpace(coding), "identity") {
			return nil, errors.New("下载内容编码不符合核对要求")
		}
	}
	if resp.ContentLength > size || (exact && resp.ContentLength >= 0 && resp.ContentLength != size) {
		return nil, errReleaseMismatch
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, size+1))
	if err != nil || ctx.Err() != nil {
		return nil, manifestRequestError(ctx)
	}
	if int64(len(data)) > size || (exact && int64(len(data)) != size) {
		return nil, errReleaseMismatch
	}
	return data, nil
}
