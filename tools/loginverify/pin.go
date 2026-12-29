package main

import (
	"bytes"
	"crypto/sha256"
	"errors"
	"fmt"
)

// 与 generate-integrity.mjs 逐字节一致。登录 HTML 承载摘要，不能把自己算入清单。
// 路径、类型和构建号在 parseManifest 校验过，不能含制表符或换行。
func resourcesDigest(m *Manifest) string {
	hash := sha256.New()
	fmt.Fprintf(hash, "poker-resources-v1\n%s\n", m.Build)
	for _, e := range m.Entries {
		if e.Path == "/" && e.Type == "html" {
			continue
		}
		fmt.Fprintf(hash, "%s\t%s\t%d\t%s\n", e.Type, e.Path, e.Size, e.SHA256)
	}
	return fmt.Sprintf("%x", hash.Sum(nil))
}

func verifyLoginResources(html []byte, m *Manifest) error {
	const tag = `<meta name="poker-resources-sha256" content="`
	expected := `<head>` + tag + resourcesDigest(m) + `">`
	if len(m.Entries) < 2 || bytes.Count(html, []byte("poker-resources-sha256")) != 1 ||
		!bytes.Contains(html, []byte(expected)) {
		return errors.New("登录页固定的资源摘要与清单不符，请核对发布版本")
	}
	return nil
}
