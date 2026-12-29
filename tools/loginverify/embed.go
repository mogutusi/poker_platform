//go:build bundled

package main

import "embed"

// integrity/package_windows.py 在隔离构建目录中仅放入核验清单包含的资源。
//
//go:embed bundle
var frontend embed.FS

func init() { embeddedUI = frontend }
