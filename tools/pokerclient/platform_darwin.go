//go:build darwin && !ios

package main

import (
	"errors"
	"os/exec"

	"github.com/ebitengine/purego"
	"github.com/ebitengine/purego/objc"
	"github.com/wailsapp/wails/v3/pkg/application"

	"poker_platform/tools/pokerclient/internal/vault"
)

// Wails locks the process entry goroutine to the main OS thread. The initial
// credential window and startup errors may precede application.New, so load
// AppKit directly. No terminal, subprocess, WebView or script sees the key.
func prepareConsole() error {
	_, err := purego.Dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", purego.RTLD_NOW|purego.RTLD_GLOBAL)
	return err
}

func focusConsole() {}

// Wails' normal macOS Quit uses terminate:, which can exit without returning
// from app.Run. For a confirmed update, stop the main loop instead and wake
// its nextEventMatchingMask: wait so Go can recheck the staged app and run it.
func quitForRestart(_ *application.App) func() {
	return func() {
		application.InvokeSync(func() {
			app := appkit("NSApplication").send("sharedApplication")
			app.send("stop:", objc.ID(0))
			wake := appkit("NSEvent").send(
				"otherEventWithType:location:modifierFlags:timestamp:windowNumber:context:subtype:data1:data2:",
				15, struct{ X, Y float64 }{}, 0, float64(0), 0, objc.ID(0), int16(0), 0, 0)
			app.send("postEvent:atStart:", wake, true)
		})
	}
}

func promptProfile(home, site string, rebind bool) (*vault.Profile, error) {
	if !rebind {
		p, err := vault.Load(home, site)
		if p != nil || err != nil {
			return p, err
		}
	}
	return bindNative(home, site, rebind)
}

func rebindProfile(home, site string) (*vault.Profile, error) {
	// Wails bindings run off the AppKit main thread.
	return application.InvokeSyncWithResultAndError(func() (*vault.Profile, error) {
		return bindNative(home, site, true)
	})
}

type cocoa objc.ID
type frame struct{ X, Y, Width, Height float64 }

func appkit(name string) cocoa { return cocoa(objc.GetClass(name)) }
func (c cocoa) send(action string, args ...any) cocoa {
	return cocoa(objc.ID(c).Send(objc.RegisterName(action), args...))
}
func ns(s string) cocoa { return appkit("NSString").send("stringWithUTF8String:", s) }

func nativeAlert(title, message string) cocoa {
	app := appkit("NSApplication").send("sharedApplication")
	app.send("setActivationPolicy:", 0)
	app.send("activateIgnoringOtherApps:", true)
	alert := appkit("NSAlert").send("new")
	alert.send("setMessageText:", ns(title))
	alert.send("setInformativeText:", ns(message))
	return alert
}

func showStartupError(err error) {
	var child *exec.ExitError
	if errors.As(err, &child) || appkit("NSAlert") == 0 {
		return
	}
	pool := appkit("NSAutoreleasePool").send("new")
	defer pool.send("drain")
	alert := nativeAlert("德州扑克启动失败", err.Error())
	defer alert.send("release")
	alert.send("setAlertStyle:", 2)
	alert.send("addButtonWithTitle:", ns("关闭"))
	alert.send("runModal")
}

// Before Wails installs its menus, an NSTextField needs responder-chain
// commands for the usual Command-V and Command-A keyboard shortcuts.
func editMenu() {
	app := appkit("NSApplication").send("sharedApplication")
	if app.send("mainMenu") != 0 {
		return
	}
	menu := appkit("NSMenu").send("new")
	defer menu.send("release")
	edit := appkit("NSMenu").send("alloc").send("initWithTitle:", ns("编辑"))
	defer edit.send("release")
	const add = "addItemWithTitle:action:keyEquivalent:"
	menu.send(add, ns("PokerVerify"), objc.SEL(0), ns(""))
	menu.send(add, ns("编辑"), objc.SEL(0), ns("")).send("setSubmenu:", edit)
	edit.send(add, ns("粘贴"), objc.RegisterName("paste:"), ns("v"))
	edit.send(add, ns("全选"), objc.RegisterName("selectAll:"), ns("a"))
	app.send("setMainMenu:", menu)
}

func inputField(panel cocoa, label, placeholder string, y float64) cocoa {
	caption := appkit("NSTextField").send("labelWithString:", ns(label))
	caption.send("setFrame:", frame{0, y + 29, 380, 18})
	panel.send("addSubview:", caption)
	field := appkit("NSTextField").send("alloc").send("initWithFrame:", frame{0, y, 380, 26})
	defer field.send("release") // retained by panel
	field.send("setEditable:", true)
	field.send("setSelectable:", true)
	field.send("cell").send("setUsesSingleLineMode:", true)
	field.send("setPlaceholderString:", ns(placeholder))
	panel.send("addSubview:", field)
	return field
}

// Copy directly into a bounded, clearable Go buffer. Don't convert K_user
// into a Go string or retain a pointer to an autoreleased NSString's storage.
func readField(field cocoa, dst []byte) []byte {
	const utf8 = 4 // NSUTF8StringEncoding
	s := field.send("stringValue")
	n := int(s.send("lengthOfBytesUsingEncoding:", utf8))
	if n <= 0 || n >= len(dst) || !objc.Send[bool](objc.ID(s),
		objc.RegisterName("getCString:maxLength:encoding:"), &dst[0], len(dst), utf8) {
		return nil
	}
	return dst[:n]
}

func bindNative(home, site string, rebind bool) (*vault.Profile, error) {
	pool := appkit("NSAutoreleasePool").send("new")
	defer pool.send("drain")
	title := "绑定游戏账号"
	if rebind {
		title = "换账号或密钥"
	}
	detail := site + "\n密钥输入时可见，请勿共享屏幕。登录成功后才会保存新绑定。"
	alert := nativeAlert(title, detail)
	defer alert.send("release")
	editMenu()
	alert.send("setAlertStyle:", 1)
	alert.send("addButtonWithTitle:", ns("继续")).send("setKeyEquivalent:", ns("\r"))
	alert.send("addButtonWithTitle:", ns("取消")).send("setKeyEquivalent:", ns("\033"))
	panel := appkit("NSView").send("alloc").send("initWithFrame:", frame{0, 0, 380, 110})
	defer panel.send("release")
	name := inputField(panel, "账号", "请输入游戏账号", 61)
	key := inputField(panel, "个人密钥 K_user", "请输入 32 位十六进制密钥", 2)
	name.send("setNextKeyView:", key)
	alert.send("setAccessoryView:", panel)
	window := alert.send("window")
	window.send("setInitialFirstResponder:", name)
	defer key.send("setStringValue:", ns(""))
	for {
		choice := alert.send("runModal")
		window.send("endEditingFor:", panel)
		if choice != 1000 { // NSAlertFirstButtonReturn
			return nil, nil
		}
		var account, secret [256]byte
		p, err := vault.FromInput(home, site, string(readField(name, account[:])), readField(key, secret[:]))
		clear(secret[:])
		key.send("setStringValue:", ns(""))
		if !errors.Is(err, vault.ErrInput) {
			return p, err
		}
		alert.send("setInformativeText:", ns(err.Error()+"。\n"+detail))
		window.send("setInitialFirstResponder:", key)
	}
}
