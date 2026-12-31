package vault

import (
	"os"
	"strings"

	"golang.org/x/sys/windows"
)

// Record the actual column after the Chinese prompt instead of guessing its
// width from bytes or runes. This cannot remove a recording or screenshot.
func beginKeyEntry() func(int) {
	h := windows.Handle(os.Stdout.Fd())
	var before windows.ConsoleScreenBufferInfo
	if windows.GetConsoleScreenBufferInfo(h, &before) != nil || before.Size.X < 1 {
		return func(int) {}
	}
	return func(n int) {
		var after windows.ConsoleScreenBufferInfo
		if n == 0 || windows.GetConsoleScreenBufferInfo(h, &after) != nil || after.Size.X != before.Size.X {
			return
		}
		// The valid key is all ASCII. Account for wrap and scrolling at Enter.
		x := before.CursorPosition.X
		rows := 1 + (int(x)+n)/int(after.Size.X)
		pos := after.CursorPosition
		if rows > int(pos.Y) {
			return
		}
		start := windows.Coord{X: x, Y: pos.Y - int16(rows)}
		if windows.SetConsoleCursorPosition(h, start) == nil {
			_, _ = os.Stdout.WriteString(strings.Repeat(" ", n))
			_ = windows.SetConsoleCursorPosition(h, pos)
		}
	}
}
