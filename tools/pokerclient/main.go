package main

import (
	"context"
	"embed"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"sync/atomic"

	"github.com/emmansun/gmsm/sm2"
	"github.com/wailsapp/wails/v3/pkg/application"
	"github.com/wailsapp/wails/v3/pkg/events"
	"poker_platform/tools/pokerclient/internal/release"
)

//go:generate python3 -B stage.py
//go:embed bundle
var seed embed.FS

// Pinned by the packager, never learned from the network or the renderer.
var (
	site          = "http://mogutusi.ddns.net:18443"
	onlinePublic  string
	releasePublic string
	seedSequence  = "1"
	exeVersion    = "1"
)

type pages struct{ current atomic.Pointer[desktopUI] }

func (p *pages) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	p.current.Load().ServeHTTP(w, r)
}

// Cover both window-close requests and application-level Quit on macOS.
func (c *Client) canQuit() bool {
	state := c.restart.Load()
	return state != updating && state != awaitingConfirmation
}

func (c *Client) onWindowClosing(event *application.WindowEvent) {
	if !c.canQuit() {
		event.Cancel()
	}
}

func main() {
	err := prepareConsole()
	if err == nil {
		err = run()
	}
	if err != nil {
		fmt.Println("[错误]", err)
		showStartupError(err)
		if runtime.GOOS != "android" {
			os.Exit(1)
		}
	}
}

func run() error {
	var rebind bool
	if runtime.GOOS != "android" && runtime.GOOS != "darwin" {
		flag.BoolVar(&rebind, "rebind", false, "在控制台重新绑定账号或密钥")
		flag.Parse()
		if flag.NArg() != 0 {
			return errors.New("请使用 Start.cmd 启动")
		}
		fmt.Println("[提示] 德州扑克 Windows 客户端。游戏期间请勿关闭本窗口！")
	}
	pub, err := hex.DecodeString(onlinePublic)
	if err != nil {
		return errors.New("服务器公钥无效")
	}
	if _, err = sm2.NewPublicKey(pub); err != nil {
		return errors.New("缺少服务器验证公钥")
	}
	endpoint, err := url.Parse(site)
	if err != nil || endpoint.Hostname() == "" || endpoint.Scheme != "http" || site != "http://"+endpoint.Host {
		return errors.New("站点地址无效")
	}
	seq, err := strconv.ParseUint(seedSequence, 10, 64)
	if err != nil || seq == 0 {
		return errors.New("版本号无效")
	}
	version, err := strconv.ParseUint(exeVersion, 10, 64)
	if err != nil || version == 0 {
		return errors.New("客户端版本号无效")
	}
	var dir string
	switch runtime.GOOS {
	case "windows":
		dir = os.Getenv("LOCALAPPDATA")
	case "darwin":
		dir, err = os.UserConfigDir()
	case "android":
		dir = androidHome()
	default:
		if endpoint.Hostname() != "127.0.0.1" || os.Getenv("WAILS_SERVER_HOST") != "" && os.Getenv("WAILS_SERVER_HOST") != "127.0.0.1" {
			return errors.New("联调程序仅限测试环境")
		}
		dir, err = os.UserCacheDir()
	}
	if err != nil || !filepath.IsAbs(dir) {
		return errors.New("无法确定用户数据目录")
	}
	home := filepath.Join(dir, "PokerVerify", "Desktop")
	updater := &release.Client{Dir: filepath.Join(home, "releases"), Site: site, PublicKey: releasePublic,
		Seed: seed, SeedSeq: seq, ExeVersion: version, Validate: func(files fs.FS) error { _, e := loadUI(files); return e },
	}
	if runtime.GOOS == "android" || runtime.GOOS == "darwin" {
		updater.Target = runtime.GOOS + "-" + runtime.GOARCH
		updater.Dir = filepath.Join(updater.Dir, updater.Target)
	}
	if runtime.GOOS == "android" {
		updater.PackagePath = androidPackage()
		updater.Installer = installAPK
	}
	current, seq, err := updater.Current()
	if errors.Is(err, release.ErrRestart) {
		return updater.RunNext()
	}
	if err != nil {
		return err
	}
	ui, err := loadUI(current)
	if err != nil {
		return err
	}
	fmt.Printf("[通过] 已核验页面及资源共 %d 项，版本 %d，构建号 %s。\n", len(ui.files), seq, ui.build)
	profile, err := promptProfile(home, site, rebind)
	if err != nil || profile == nil {
		return err
	}
	lifetime, cancel := context.WithCancel(context.Background())
	defer cancel()
	client := &Client{lifetime: lifetime, home: home, profile: profile, serverKey: pub, updater: updater, ui: &pages{}, seq: seq,
		remote: newTransport(site, func(event notice) { application.Get().Event.Emit("poker:ws", event) })}
	client.ui.current.Store(ui)
	if runtime.GOOS == "android" {
		androidObserve(client)
	}
	app := application.New(application.Options{
		Name:       "PokerVerify",
		Mac:        application.MacOptions{ApplicationShouldTerminateAfterLastWindowClosed: true},
		Windows:    application.WindowsOptions{WebviewUserDataPath: filepath.Join(home, "WebView2")},
		Services:   []application.Service{application.NewService(client)},
		Assets:     application.AssetOptions{Handler: client.ui, DisableLogging: true},
		Server:     application.ServerOptions{Host: "127.0.0.1", Port: 19793},
		LogLevel:   slog.LevelError,
		ShouldQuit: client.canQuit,
	})
	client.quit = quitForRestart(app)
	updater.OnUpdate = func(next uint64, program bool) {
		client.beginUpdate(next, program)
		app.Event.Emit("poker:updating")
	}
	fmt.Println("[提示] 请在独立游戏窗口输入密码。需要换账号或密钥时，点击登录页的「换账号或密钥」。")
	opts := application.WebviewWindowOptions{
		Title: "德州扑克", Width: 1280, Height: 800, MinWidth: 840, MinHeight: 600, URL: "/",
		BackgroundColour: application.NewRGB(12, 20, 22),
		DevToolsEnabled:  false, DefaultContextMenuDisabled: true,
		Windows: application.WindowsWindow{PasswordAutosaveEnabled: false},
		Permissions: map[application.PermissionType]application.Permission{
			application.PermissionMicrophone: application.PermissionDeny, application.PermissionCamera: application.PermissionDeny,
			application.PermissionGeolocation: application.PermissionDeny, application.PermissionNotifications: application.PermissionDeny,
			application.PermissionClipboardRead: application.PermissionDeny,
		},
	}
	if runtime.GOOS == "android" {
		opts.MinWidth, opts.MinHeight = 0, 0
	}
	window := app.Window.NewWithOptions(opts)
	window.RegisterHook(events.Common.WindowClosing, client.onWindowClosing)
	err = app.Run()
	cancel()
	restart := client.close()
	if err != nil || !restart {
		return err
	}
	return updater.RunNext()
}
