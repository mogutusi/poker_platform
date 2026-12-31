//go:build !windows

package vault

import (
	"fmt"
	"os"

	"golang.org/x/term"
)

func beginKeyEntry() func(int) {
	return func(n int) {
		if width, _, err := term.GetSize(int(os.Stdout.Fd())); err == nil && width > n+len(keyPrompt) {
			fmt.Print("\x1b[1A\r\x1b[2K" + keyPrompt + "\n")
		}
	}
}
