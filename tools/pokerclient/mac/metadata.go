// Package mac shares the initial app's metadata with the update installer.
package mac

import (
	_ "embed"
	"strconv"
	"strings"
)

//go:embed Info.plist.in
var template string

func Info(version uint64) []byte {
	return []byte(strings.ReplaceAll(template, "@VERSION@", strconv.FormatUint(version, 10)))
}
