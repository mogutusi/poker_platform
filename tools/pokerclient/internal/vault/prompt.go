package vault

import (
	"bufio"
	"bytes"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"

	"golang.org/x/term"
)

var ErrInput = errors.New("请输入 1 至 15 个字符的账号和 32 位十六进制密钥")

// Load recovers a pending or previously saved native binding. As with Prompt,
// a missing or unreadable record format may be replaced only after login.
func Load(dir, site string) (*Profile, error) {
	if dir == "" || !validText(site) || len(site) > 2048 {
		return nil, errRecord
	}
	if pending := resume(dir, site); pending != nil {
		return pending, nil
	}
	p, err := New(dir, site, "", nil)
	if errors.Is(err, os.ErrNotExist) || errors.Is(err, errRecord) {
		return nil, nil
	}
	return p, err
}

// FromInput accepts a native dialog's editable hex bytes. The caller clears
// the dialog and its input buffer. No Wails binding accepts these parameters.
func FromInput(dir, site, name string, input []byte) (*Profile, error) {
	name = strings.TrimSpace(name)
	key, err := decodeKey(input)
	defer clear(key)
	if err != nil || !validName(name) {
		return nil, ErrInput
	}
	return New(dir, site, name, key)
}

// Prompt never accepts a key via a command line, environment variable or pipe.
func Prompt(dir, site string, rebind bool) (*Profile, error) {
	if dir == "" || !validText(site) || len(site) > 2048 {
		return nil, errRecord
	}
	fmt.Println("[站点]", site)
	if !rebind {
		if p := resume(dir, site); p != nil {
			fmt.Println("[账号]", p.Name, "· 更新前的绑定已暂存，请在游戏窗口重新输入密码。")
			return p, nil
		}
		p, err := New(dir, site, "", nil)
		if err == nil {
			fmt.Println("[账号]", p.Name, "· 已记住 K_user，请在登录页输入密码")
			return p, nil
		}
		if errors.Is(err, errRecord) {
			fmt.Println("[提示] 本机绑定记录无法识别，请重新输入账号和密钥。登录成功后才会替换旧记录。")
		} else if !errors.Is(err, os.ErrNotExist) {
			return nil, err
		}
	}
	return console(dir, site, false)
}

// Rebind is invoked from the login window. A cancelled prompt leaves the
// caller's current profile (including any update handoff) untouched.
func Rebind(dir, site string) (*Profile, error) {
	if dir == "" || !validText(site) || len(site) > 2048 {
		return nil, errRecord
	}
	fmt.Println("[站点]", site)
	fmt.Println("[重绑] 账号或密钥留空并按回车可取消。登录成功后才会更换本机绑定。")
	return console(dir, site, true)
}

func console(dir, site string, optional bool) (*Profile, error) {
	if !term.IsTerminal(int(os.Stdin.Fd())) {
		return nil, errors.New("请从交互式控制台启动客户端，无法安全读取 K_user")
	}
	return bind(dir, site, optional, os.Stdin, os.Stdout, beginKeyEntry)
}

const keyPrompt = "[绑定] 请输入 K_user（32 位，输入时可见）："

func bind(dir, site string, optional bool, in io.Reader, out io.Writer, begin func() func(int)) (*Profile, error) {
	reader := bufio.NewReader(in)
	var name string
	for {
		fmt.Fprint(out, "[绑定] 请输入账号：")
		line, err := reader.ReadString('\n')
		if err != nil {
			return nil, errors.New("账号输入已取消")
		}
		name = strings.TrimSpace(line)
		if optional && name == "" {
			return nil, nil
		}
		if validName(name) {
			break
		}
		fmt.Fprintln(out, "[提示] 请输入 1 至 15 个字符的账号。")
	}
	for {
		fmt.Fprint(out, keyPrompt)
		erase := begin()
		// The console echoes the editable input. Never log a second copy.
		input, err := reader.ReadSlice('\n')
		// Discard an oversized paste as one failed attempt, not as several
		// keys. Clear the reader's own backing buffer after each fragment.
		skipped := 0
		for err == bufio.ErrBufferFull {
			skipped += len(input)
			clear(input)
			input, err = reader.ReadSlice('\n')
		}
		if err != nil {
			clear(input)
			return nil, errors.New("无法读取 K_user，请重新打开控制台")
		}
		erase(skipped + len(bytes.TrimRight(input, "\r\n")))
		if skipped != 0 {
			clear(input)
			fmt.Fprintln(out, "[提示] K_user 过长，请重新输入。")
			continue
		}
		if optional && len(bytes.TrimSpace(input)) == 0 {
			clear(input)
			return nil, nil
		}
		key, err := decodeKey(input)
		clear(input)
		if err != nil {
			fmt.Fprintln(out, "[提示]", err)
			continue
		}
		defer clear(key)
		return New(dir, site, name, key)
	}
}

func decodeKey(input []byte) ([]byte, error) {
	input = bytes.TrimSpace(input)
	key := make([]byte, keySize)
	if len(input) == hex.EncodedLen(keySize) {
		if _, err := hex.Decode(key, input); err == nil {
			return key, nil
		}
	}
	clear(key)
	return nil, errors.New("K_user 必须是 32 位十六进制密钥")
}
