package main

/*
#include <stdlib.h>
int poker_call(const char *action, const char *argument, void *result, int size);
*/
import "C"

import (
	"errors"
	"sync"
	"sync/atomic"
	"unsafe"

	"github.com/wailsapp/wails/v3/pkg/application"
	"poker_platform/tools/pokerclient/internal/vault"
)

func init() { application.RegisterAndroidMain(androidMain) }

var androidClient atomic.Pointer[Client]
var androidStartup sync.Mutex

// Wails calls main for every WebView Activity, but App.Run lasts for the
// entire process. A new Activity can reuse it even after a configuration
// change. Serialize only startup, never the entire Wails event loop.
func androidMain() {
	androidStartup.Lock()
	if client := androidClient.Load(); client != nil {
		androidStartup.Unlock()
		// Only a new WebView reaches this path. An old page may still be
		// completing Login, so reset the transport after that call returns.
		client.auth.Lock()
		client.remote.bind("")
		client.auth.Unlock()
		_, _ = androidCall("open", "")
		return
	}
	main()
	// Cancellation or startup error before androidObserve. Permit a retry.
	if androidClient.Load() == nil {
		androidStartup.Unlock()
	}
}

func androidObserve(client *Client) {
	androidClient.Store(client)
	androidStartup.Unlock()
}

// Called synchronously on Android's UI thread. Do not acquire client.auth.
//
//export pokerBlocksBack
func pokerBlocksBack() C.int {
	if c := androidClient.Load(); c != nil && !c.canQuit() {
		return 1
	}
	return 0
}

func prepareConsole() error { return nil }
func focusConsole()         {}

// This bridge is private to Go and the Android activity. No Wails method
// accepts a key, APK path, or command for this bridge from the WebView.
func androidCall(action, argument string) ([]byte, error) {
	op, arg := C.CString(action), C.CString(argument)
	defer C.free(unsafe.Pointer(op))
	defer C.free(unsafe.Pointer(arg))
	buf := make([]byte, 4096)
	n := C.poker_call(op, arg, unsafe.Pointer(&buf[0]), C.int(len(buf)))
	if n < 0 {
		clear(buf)
		return nil, errors.New("无法与安卓窗口通信")
	}
	return buf[:n], nil
}

func androidHome() string {
	path, _ := androidCall("home", "")
	return string(path)
}

func androidPackage() string {
	path, _ := androidCall("package", "")
	return string(path)
}

func showStartupError(error) { _, _ = androidCall("error", "") }

func promptProfile(home, site string, rebind bool) (*vault.Profile, error) {
	var p *vault.Profile
	var err error
	if !rebind {
		p, err = vault.Load(home, site)
		if err != nil {
			return nil, err
		}
	}
	if p == nil {
		p, err = readBinding(home, site, "first")
		if err != nil || p == nil {
			return nil, err
		}
	}
	// Wails will only wait 10 seconds for the asset handler to start, so
	// postpone the first load until the user has finished the native prompt.
	if _, err = androidCall("open", ""); err != nil {
		p.Close()
		return nil, err
	}
	return p, nil
}

func rebindProfile(home, site string) (*vault.Profile, error) {
	return readBinding(home, site, "rebind")
}

func readBinding(home, site, action string) (*vault.Profile, error) {
	retry := action + "Retry"
	for {
		// Empty means cancel. Otherwise the first 32 bytes are ASCII hex,
		// followed by the UTF-8 account name. Only the name becomes a string.
		data, err := androidCall(action, "")
		if err != nil || len(data) == 0 {
			return nil, err
		}
		if len(data) <= 32 {
			clear(data)
			return nil, errors.New("绑定信息不完整")
		}
		p, err := vault.FromInput(home, site, string(data[32:]), data[:32])
		clear(data)
		if !errors.Is(err, vault.ErrInput) {
			return p, err
		}
		action = retry
	}
}

func installAPK(path string) error {
	result, err := androidCall("install", path)
	if err != nil {
		return err
	}
	switch string(result) {
	case "started":
		return nil
	case "permission":
		return errors.New("请允许本应用安装更新，返回游戏后再点一次确认安装")
	default:
		return errors.New("无法启动系统安装程序，请核对安装包和系统设置")
	}
}
