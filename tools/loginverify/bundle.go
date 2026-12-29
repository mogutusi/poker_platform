package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io/fs"
	"time"
)

// 发布包内置清单和按内容摘要命名的文件。普通开发构建仍可单独检查远程站点。
var embeddedUI fs.FS

func bundledRelease(ctx context.Context, files fs.FS, source string, auto bool) (*Manifest, snapshot, error) {
	var manifest *Manifest
	var err error
	if source == "" {
		raw, readErr := fs.ReadFile(files, "bundle/login.json")
		if readErr != nil {
			return nil, nil, errors.New("无法读取内置清单，请重新下载完整启动器")
		}
		manifest, err = parseManifest(raw, time.Now())
	} else {
		manifest, err = loadManifest(ctx, source, time.Now())
	}
	if auto && errors.Is(err, errManifestExpired) && source != DefaultManifestURL {
		fmt.Println("清单已到期，正在从 GitHub 获取有效清单。")
		manifest, err = loadManifest(ctx, DefaultManifestURL, time.Now())
	}
	if err != nil {
		return nil, nil, err
	}

	// 先整套核验再打开本机端口。续期时不可混用新清单与旧文件。
	filesByRoute := make(snapshot, len(manifest.Entries))
	for _, entry := range manifest.Entries {
		if err := ctx.Err(); err != nil {
			return nil, nil, err
		}
		data, err := fs.ReadFile(files, "bundle/"+entry.SHA256)
		if err != nil {
			return nil, nil, fmt.Errorf("缺少与清单匹配的内置文件 %s，请下载最新版完整启动器", entry.Path)
		}
		sum := sha256.Sum256(data)
		if int64(len(data)) != entry.Size || hex.EncodeToString(sum[:]) != entry.SHA256 {
			return nil, nil, fmt.Errorf("内置文件 %s 核验失败，请重新下载完整启动器", entry.Path)
		}
		filesByRoute[fileKey{entry.Path, entry.Type}] = data
	}
	if err := verifyLoginResources(filesByRoute[fileKey{"/", "html"}], manifest); err != nil {
		return nil, nil, err
	}
	if !time.Now().Before(manifest.ExpiresAt) {
		return nil, nil, errManifestExpired
	}
	return manifest, filesByRoute, nil
}
