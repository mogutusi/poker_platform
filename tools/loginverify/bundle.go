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

func bundledRelease(ctx context.Context, files fs.FS) (*Manifest, snapshot, error) {
	raw, err := fs.ReadFile(files, "bundle/login.json")
	if err != nil {
		return nil, nil, errors.New("无法读取内置清单，请重新下载完整启动器")
	}
	manifest, err := parseManifest(raw, time.Now())
	if err != nil {
		return nil, nil, err
	}

	// 只使用随程序发布的清单。完整核验成功后才向游戏站点查询当前版本。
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
	if manifest.Version == 1 && !time.Now().Before(manifest.ExpiresAt) {
		return nil, nil, errManifestExpired
	}
	return manifest, filesByRoute, nil
}
