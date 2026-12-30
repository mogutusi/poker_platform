package main

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// 只记录不含路径和凭据的站点。浏览器另行管理本机记住的 K_user。
func savedSiteFile() string {
	dir, err := os.UserConfigDir()
	if err != nil {
		return ""
	}
	return filepath.Join(dir, "PokerVerify", "site.txt")
}

func savedSite(file string) string {
	if b, err := os.ReadFile(file); err == nil && len(b) <= 2048 {
		if u, err := site(strings.TrimSpace(string(b))); err == nil {
			return u.String()
		}
	}
	return ""
}

func saveSite(file string, base *url.URL) error {
	if file == "" {
		return errors.New("配置目录不可用")
	}
	if err := os.MkdirAll(filepath.Dir(file), 0700); err != nil {
		return err
	}
	return os.WriteFile(file, []byte(base.String()+"\n"), 0600)
}

// 非内置工具的远程核验流程。内置启动器不使用 GitHub 续期。
// -manifest 显式选取的清单默认严格固定，手工核验不换版本。
func verifyRelease(ctx context.Context, base *url.URL, source string, auto, onlyHome bool) (*Manifest, snapshot, error) {
	manifest, err := loadManifest(ctx, source, time.Now())
	var files snapshot
	if err == nil {
		files, err = download(ctx, base, manifest, onlyHome)
	}
	if err != nil && auto && source != DefaultManifestURL && (errors.Is(err, errManifestExpired) || errors.Is(err, errReleaseMismatch)) {
		fmt.Println("随包版本已过期或与站点不匹配，正在从项目 GitHub 获取有效清单。")
		updated, loadErr := loadManifest(ctx, DefaultManifestURL, time.Now())
		if loadErr != nil {
			return nil, nil, fmt.Errorf("无法取得新版清单，请检查网络或下载新版核验包。%w", loadErr)
		}
		if manifest != nil && updated.IssuedAt.Before(manifest.IssuedAt) {
			return nil, nil, errors.New("拒绝使用早于随包版本的清单")
		}
		manifest = updated
		files, err = download(ctx, base, manifest, onlyHome)
	}
	if err != nil {
		return nil, nil, err
	}
	if manifest.Version == 1 && !time.Now().Before(manifest.ExpiresAt) {
		return nil, nil, errManifestExpired
	}
	return manifest, files, nil
}
