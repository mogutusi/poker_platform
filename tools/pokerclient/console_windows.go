package main

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"golang.org/x/sys/windows"
)

var kernel = windows.NewLazySystemDLL("kernel32.dll")

// v1/v2 start the cached EXE asynchronously. Their Start.cmd can consume
// the child's input or close its console before the login page is ready.
// Only that legacy path needs its own terminal. v3+ wait for their child.
func prepareConsole() error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	if os.Getenv("POKER_CLIENT_WAITING_PARENT") == "1" ||
		!strings.HasPrefix(filepath.Base(exe), "Poker-") ||
		!strings.EqualFold(filepath.Base(filepath.Dir(exe)), "bin") {
		return nil
	}

	kernel.NewProc("FreeConsole").Call()
	if ok, _, _ := kernel.NewProc("AllocConsole").Call(); ok == 0 {
		return errors.New("无法打开独立控制台，请解压新版安装包后运行 Start.cmd")
	}
	// Windows may retain STARTF_USESTDHANDLES values after AllocConsole.
	// Keep the detached os.File wrappers alive so their finalizers cannot
	// close a newly allocated handle that happens to have the same number.
	detached = [3]*os.File{os.Stdin, os.Stdout, os.Stderr}
	for _, stream := range []struct {
		name   string
		id     uint32
		target **os.File
	}{
		{"CONIN$", windows.STD_INPUT_HANDLE, &os.Stdin},
		{"CONOUT$", windows.STD_OUTPUT_HANDLE, &os.Stdout},
		{"CONOUT$", windows.STD_ERROR_HANDLE, &os.Stderr},
	} {
		f, err := os.OpenFile(stream.name, os.O_RDWR, 0)
		if err != nil {
			return err
		}
		if err := windows.SetStdHandle(stream.id, windows.Handle(f.Fd())); err != nil {
			f.Close()
			return err
		}
		*stream.target = f
	}
	_ = windows.SetConsoleCP(65001)
	_ = windows.SetConsoleOutputCP(65001)
	return nil
}

var detached [3]*os.File

func focusConsole() {
	if window, _, _ := kernel.NewProc("GetConsoleWindow").Call(); window != 0 {
		windows.NewLazySystemDLL("user32.dll").NewProc("SetForegroundWindow").Call(window)
	}
}

func showStartupError(err error) {
	var child *exec.ExitError
	if errors.As(err, &child) {
		return // The child already showed the underlying error.
	}
	message, _ := windows.UTF16PtrFromString("客户端启动失败。\n" + err.Error())
	title, _ := windows.UTF16PtrFromString("德州扑克")
	_, _ = windows.MessageBox(0, message, title, windows.MB_OK|windows.MB_ICONERROR)
}
