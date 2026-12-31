package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"runtime"
	"sync"
	"sync/atomic"
	"time"

	"poker_platform/tools/pokerclient/internal/bootstrap"
	"poker_platform/tools/pokerclient/internal/release"
	"poker_platform/tools/pokerclient/internal/vault"
)

// Only the explicit exported methods of this type are bound to Wails.
type Client struct {
	lifetime  context.Context
	home      string
	profile   *vault.Profile
	remote    *transport
	serverKey []byte
	updater   *release.Client
	ui        *pages
	seq       uint64
	quit      func()
	auth      sync.Mutex
	rebinding bool
	restart   atomic.Uint32 // The native window close hook must not wait on network I/O under auth.
	stopping  bool
}

const (
	noRestart uint32 = iota
	updating
	awaitingConfirmation
	restartConfirmed
)

func (c *Client) beginUpdate(next uint64, program bool) {
	c.restart.Store(updating)
	if program {
		fmt.Printf("[更新] 正在下载并校验版本 %d 的客户端和页面。\n", next)
	} else {
		fmt.Printf("[更新] 正在更新页面到版本 %d，无需重启客户端。\n", next)
	}
}

type profileInfo struct {
	Platform        string `json:"platform"`
	Name            string `json:"name"`
	Saved           bool   `json:"saved"`
	Pending         bool   `json:"pending"`
	RestartRequired bool   `json:"restartRequired,omitempty"`
}

func (c *Client) info() profileInfo {
	return profileInfo{Platform: runtime.GOOS, Name: c.profile.Name, Saved: c.profile.Saved(), Pending: c.profile.Pending(),
		RestartRequired: c.restart.Load() == awaitingConfirmation}
}

// A normal window close must never launch a staged trial without approval.
func (c *Client) close() bool {
	c.auth.Lock()
	defer c.auth.Unlock()
	c.stopping = true
	c.profile.Close()
	c.remote.bind("")
	return c.restart.Swap(noRestart) == restartConfirmed
}

// Restart is only exposed as a confirmation. The caller cannot provide the
// program, arguments or receipt. RunNext revalidates them after Wails exits.
func (c *Client) Restart() bool {
	if !c.auth.TryLock() {
		return false
	}
	defer c.auth.Unlock()
	if c.restart.Load() != awaitingConfirmation || c.stopping || c.lifetime.Err() != nil {
		return false
	}
	if c.updater != nil && c.updater.Installer != nil {
		// The system may ask for permission or the player may cancel. Keep
		// the same verified candidate available for another explicit tap.
		return c.updater.Install() == nil
	}
	c.restart.Store(restartConfirmed)
	c.stopping = true
	fmt.Println("[重启] 已确认，正在重新打开游戏窗口。请保持控制台开启。")
	go c.quit()
	return true
}

func (c *Client) Profile() (profileInfo, error) {
	c.auth.Lock()
	defer c.auth.Unlock()
	if err := c.updater.Ready(); err != nil {
		return profileInfo{}, errors.New("无法确认新版本，请重新启动")
	}
	return c.info(), nil
}

// Native entry only. Never pass K_user to or from the WebView.
func (c *Client) Rebind() (profileInfo, error) {
	if !c.auth.TryLock() {
		return profileInfo{}, errors.New("正在登录，请稍等")
	}
	if c.rebinding || c.stopping || c.restart.Load() != noRestart {
		c.auth.Unlock()
		return profileInfo{}, errors.New("正在更换账号或重启，请稍等")
	}
	c.rebinding = true
	c.auth.Unlock()
	next, err := rebindProfile(c.home, site)
	c.auth.Lock()
	defer c.auth.Unlock()
	c.rebinding = false
	if c.stopping {
		if next != nil {
			next.Close()
		}
		return profileInfo{}, errors.New("客户端已关闭")
	}
	if err != nil {
		fmt.Println("[错误] 无法读取新绑定，已保留原账号。")
		return profileInfo{}, errors.New("无法读取新绑定")
	}
	if next != nil {
		c.remote.bind("")
		c.profile.Close()
		c.profile = next
	}
	fmt.Println("[账号] 请返回游戏窗口输入密码。")
	return c.info(), nil
}

type loginReply struct {
	Kind       string            `json:"kind"`
	Message    string            `json:"message,omitempty"`
	RetryAfter int               `json:"retryAfter,omitempty"`
	SID        string            `json:"sessionId,omitempty"`
	GameKey    string            `json:"gameKey,omitempty"`
	Expires    float64           `json:"expiresAt,omitempty"`
	Rotate     bool              `json:"rotateHint,omitempty"`
	Policy     *bootstrap.Timing `json:"policy,omitempty"`
	Warning    string            `json:"deviceWarning,omitempty"`
}

func fail(kind, msg string) loginReply { return loginReply{Kind: kind, Message: msg} }

func restartNotice() loginReply {
	return loginReply{Kind: "restart", Message: "新版客户端已下载并通过校验。重新打开游戏窗口后，请再次输入密码。"}
}

func (c *Client) call(path string, in, out any) loginReply {
	ctx, cancel := context.WithTimeout(c.lifetime, 20*time.Second)
	defer cancel()
	raw, err := json.Marshal(in)
	if err != nil {
		return fail("bad_response", "无法创建登录请求。")
	}
	reply, wait, err := c.remote.post(ctx, path, raw, 9<<20)
	if err != nil {
		return fail("network", "无法连接游戏服务，请检查网络和代理设置。")
	}
	switch reply.Status {
	case 429:
		if wait < 1 || wait > 30 {
			wait = 5
		}
		return loginReply{Kind: "throttled", Message: "登录请求较多，请稍后重试。", RetryAfter: wait}
	case 401:
		if path == bootstrap.OpenPath {
			return fail("rejected", "启动认证未通过。请检查系统时间、账号和密钥，需要时点击「换账号或密钥」。")
		}
		return fail("rejected", "登录未通过，请核对密码或重新登录。")
	case 200:
		if json.Unmarshal([]byte(reply.Body), out) == nil {
			return loginReply{}
		}
		return fail("bad_response", "登录响应格式错误。")
	default:
		return fail("network", "登录服务暂不可用，请稍后再试。")
	}
}

func (c *Client) Login(password string) loginReply {
	if !c.auth.TryLock() {
		return fail("throttled", "登录正在进行，请稍等。")
	}
	defer c.auth.Unlock()
	if c.rebinding || c.stopping {
		return fail("throttled", "正在更换账号或重启，请稍等。")
	}
	if c.restart.Load() == awaitingConfirmation {
		return restartNotice()
	}
	if password == "" || len(password) > 4096 {
		return fail("rejected", "密码长度无效。")
	}
	key, err := c.profile.Unlock(password)
	if err != nil {
		return fail("unlock", "本机密钥解锁失败，请检查密码。若在别处改过密码或更新前输错密码，请点击「换账号或密钥」。")
	}
	defer clear(key)
	fmt.Println("[认证] 正在核对游戏服务器身份……")
	attempt, err := bootstrap.Begin(c.profile.Name, key, time.Now())
	if err != nil {
		return fail("bad_response", "无法生成启动请求。")
	}
	var reply bootstrap.Reply
	if bad := c.call(bootstrap.OpenPath, attempt.Hello, &reply); bad.Kind != "" {
		return bad
	}
	session, err := attempt.Accept(reply, key, c.serverKey, time.Now())
	if err != nil {
		return fail("bad_response", "服务器身份验证失败，未发送密码。")
	}
	defer session.Close()

	fmt.Println("[版本] 服务器身份已确认，正在核验发布签名……")
	ctx, cancel := context.WithTimeout(c.lifetime, 2*time.Minute)
	defer cancel()
	if len(session.Release) == 0 || string(session.Release) == "null" {
		return fail("bad_response", "服务未提供签名版本，已停止登录。")
	}
	// Release the native window on error or a page-only update. A verified
	// executable goes straight from updating to awaitingConfirmation.
	defer c.restart.CompareAndSwap(updating, noRestart)
	assets, next, err := c.updater.Apply(ctx, session.Release)
	if errors.Is(err, release.ErrRestart) {
		if err := c.profile.Stage(password, key); err != nil {
			fmt.Println("[提示] 未能暂存新绑定。重启后请核对账号，必要时重新输入密钥。")
		}
		c.restart.Store(awaitingConfirmation)
		fmt.Println("[更新] 校验通过，等待确认。")
		return restartNotice()
	}
	if err != nil {
		fmt.Println("[错误] 无法安装已验证版本，已停止登录。", err)
		return fail("bad_response", "版本校验或下载失败，请检查网络并重试。")
	}
	if next != c.seq {
		ui, err := loadUI(assets)
		if err != nil {
			return fail("bad_response", "页面校验未通过，请重新启动。")
		}
		c.ui.current.Store(ui)
		c.seq = next
		fmt.Println("[版本] 前端已升级，重新载入登录页。")
		return fail("update", "前端已更新，请重新输入密码。")
	}

	fmt.Println("[登录] 版本核验通过，正在验证登录密码……")
	req, err := session.Request(password)
	if err != nil {
		return fail("bad_response", "启动认证已过期，请重试。")
	}
	var result struct {
		Frame string `json:"frame"`
	}
	if bad := c.call(bootstrap.LoginPath, req, &result); bad.Kind != "" {
		return bad
	}
	auth, game, err := session.Finish(result.Frame, time.Now())
	if err != nil {
		return fail("bad_response", "没有收到有效的会话确认，请检查系统时间。")
	}
	defer clear(game)
	ret := loginReply{Kind: "ok", SID: auth.SID, GameKey: hex.EncodeToString(game), Expires: auth.Exp, Rotate: *auth.Rotate, Policy: &auth.Timing}
	if !c.profile.Saved() && c.profile.Commit(password, key) != nil {
		ret.Warning = "本机加密凭据保存失败，下次启动可能需要重新绑定。"
	}
	c.remote.bind(auth.SID)
	fmt.Println("[通过] 登录成功。游戏期间请保持控制台打开。")
	return ret
}

func (c *Client) Rewrap(oldPassword, newPassword string) bool {
	c.auth.Lock()
	defer c.auth.Unlock()
	return !c.rebinding && !c.stopping && c.restart.Load() == noRestart && c.profile.Rewrap(oldPassword, newPassword) == nil
}
