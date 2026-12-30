// Windows 版登录页独立校验与本地启动器。仅依赖 Go 标准库。
package main

import (
	"bufio"
	"context"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"sync"
	"time"
)

type fileKey struct{ path, kind string }
type snapshot map[fileKey][]byte

func site(raw string) (*url.URL, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || u.Hostname() == "" || (u.Scheme != "http" && u.Scheme != "https") ||
		u.User != nil || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" ||
		u.RawPath != "" || strings.ContainsAny(u.Host, "\\%") {
		return nil, errors.New("请使用完整的 http:// 或 https:// 站点地址，可带端口，请勿附加路径或凭据")
	}
	u.Path = ""
	return u, nil
}

// 启动时先取登录页。只有发布前检查模式会同时取回全站。
func download(ctx context.Context, base *url.URL, manifest *Manifest, htmlOnly bool) (snapshot, error) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	client := &http.Client{Timeout: 30 * time.Second}
	cache := make(snapshot)
	var home Entry
	for _, e := range manifest.Entries {
		if e.Path == "/" && e.Type == "html" {
			home = e
			break
		}
	}
	if home.SHA256 == "" {
		return nil, errors.New("清单缺少登录页")
	}
	b, err := fetchVerified(ctx, client, base, home)
	if err != nil {
		return nil, fmt.Errorf("登录页核验失败，%w", err)
	}
	if err := verifyLoginResources(b, manifest); err != nil {
		return nil, err
	}
	cache[fileKey{"/", "html"}] = b
	fmt.Printf("登录页 HTML 核验通过，%d 字节\nSHA-256   %s\n", len(b), home.SHA256)
	if htmlOnly {
		return cache, nil
	}

	jobs := make(chan Entry)
	var mu sync.Mutex
	var workers sync.WaitGroup
	var failure error
	for i := 0; i < 4; i++ {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for e := range jobs {
				data, err := fetchVerified(ctx, client, base, e)
				mu.Lock()
				if err != nil && failure == nil {
					failure = fmt.Errorf("文件核验失败 %s (%s)，%w", e.Path, e.Type, err)
					cancel()
				}
				if err == nil {
					cache[fileKey{e.Path, e.Type}] = data
				}
				mu.Unlock()
				if err != nil {
					return
				}
			}
		}()
	}
dispatch:
	for _, e := range manifest.Entries {
		if e.Path == "/" && e.Type == "html" {
			continue
		}
		select {
		case jobs <- e:
		case <-ctx.Done():
			break dispatch
		}
	}
	close(jobs)
	workers.Wait()
	if failure != nil {
		return nil, failure
	}
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if len(cache) != len(manifest.Entries) {
		return nil, errors.New("未完成全部资源核验")
	}
	return cache, nil
}

func run() error {
	addr := flag.String("url", "", "站点地址，例如 https://example.org:18443")
	source := flag.String("manifest", "", "远程核验时指定可信清单，内置版启动固定使用内置清单")
	port := flag.Int("port", 19691, "本地浏览器使用的回环端口")
	checkOnly := flag.Bool("check-only", false, "验证全部文件后退出")
	htmlOnly := flag.Bool("html-only", false, "仅验证登录页 HTML，核对完退出")
	openBrowser := flag.Bool("open", runtime.GOOS == "windows", "成功后用默认浏览器打开本机副本")
	auto := flag.Bool("auto", false, "记住服务器地址")
	choose := flag.Bool("choose-site", false, "忽略本机保存的服务器地址")
	flag.Parse()
	if *auto && !*choose && *addr == "" {
		*addr = savedSite(savedSiteFile())
	}
	if *addr == "" {
		fmt.Print("请输入群内确认的服务器完整地址（含协议和端口） > ")
		line, err := bufio.NewReader(os.Stdin).ReadString('\n')
		if err != nil {
			return errors.New("未输入站点地址")
		}
		*addr = strings.TrimSpace(line)
	}
	base, err := site(*addr)
	if err != nil {
		return err
	}
	if *port < 1024 || *port > 65535 {
		return errors.New("本机端口范围为 1024 至 65535")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
	defer cancel()
	var manifest *Manifest
	var cache snapshot
	bundled := embeddedUI != nil && !*checkOnly && !*htmlOnly
	if bundled {
		if *source != "" {
			return errors.New("内置版启动仅使用内置清单。手动核对站点请加 -check-only 或 -html-only")
		}
		fmt.Printf("游戏服务器  %s\n", base)
		manifest, cache, err = bundledRelease(ctx, embeddedUI)
		if err != nil {
			return err
		}
		fmt.Println("正在向游戏服务器核对前端版本…")
		publicKey, err := hex.DecodeString(releaseVersionKey)
		if err != nil {
			return errVersionSignature
		}
		if err := checkFrontendVersion(ctx, base, manifest, publicKey); err != nil {
			return err
		}
		fmt.Println("前端版本签名核验通过")
	} else {
		fmt.Printf("核对站点  %s\n", base)
		if *source == "" {
			*source = DefaultManifestURL
		}
		manifest, cache, err = verifyRelease(ctx, base, *source, *auto && !*checkOnly && !*htmlOnly, *htmlOnly || !*checkOnly)
	}
	if err != nil {
		return err
	}
	fmt.Printf("构建版本  %s\n", manifest.Build)
	if manifest.Version == 1 {
		fmt.Printf("旧版清单过期时间  %s\n", manifest.ExpiresAt.Local().Format(time.RFC3339))
	}
	if base.Scheme == "http" {
		fmt.Println("提醒：HTTP 下只能核验前端文件，无法凭此确认游戏服务器身份。")
	}
	if *htmlOnly {
		fmt.Println("只核对了 HTML，未核对脚本。")
		return nil
	}
	if *checkOnly {
		fmt.Printf("完整核验通过，共 %d 个条目。\n", len(cache))
		return nil
	}

	listener, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", *port))
	if err != nil {
		return errors.New("无法独占本机端口，请关闭旧启动器或指定其他端口")
	}
	defer listener.Close()
	if *auto && saveSite(savedSiteFile(), base) != nil {
		fmt.Println("无法保存服务器地址，下次启动请重新输入。")
	}
	host := listener.Addr().String()
	server := &http.Server{Handler: localApp(host, base, cache, manifest),
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 30 * time.Second, IdleTimeout: time.Minute}
	entry := "http://" + host + "/"
	if bundled {
		fmt.Printf("内置前端已全部核验，共 %d 项。登录和牌局仍需联网。\n", len(cache))
	} else {
		fmt.Println("其余资源加载时逐个验证。")
	}
	fmt.Printf("只在这个本机地址输入凭据  %s\n请保留本窗口，离桌后按 Ctrl+C 关闭。\n", entry)
	if *openBrowser && runtime.GOOS == "windows" {
		// 固定 loopback URL，不把用户输入传给系统程序。
		if err := exec.Command("rundll32.exe", "url.dll,FileProtocolHandler", entry).Start(); err != nil {
			fmt.Println("未能自动启动浏览器，请手动打开上面显示的本机地址。")
		}
	}
	return server.Serve(listener)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "未通过或启动失败。请勿输入密码和密钥。", err)
		if runtime.GOOS == "windows" && len(os.Args) == 1 {
			fmt.Print("按回车关闭窗口")
			bufio.NewReader(os.Stdin).ReadString('\n')
		}
		os.Exit(1)
	}
}
