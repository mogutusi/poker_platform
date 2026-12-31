# macOS 桌面客户端

在 `tools/pokerclient` 中运行。打包复用已经生成的 `bundle/` 和 `pins/{online,release}.pub`。首次构建或更新网页后先运行 `python3 -B stage.py`。打包脚本只读取公开验证密钥。

```sh
python3 -B mac/test_package_mac.py
go test -run TestWriteMacBundle ./internal/release
python3 -B mac/package_mac.py --seq 5 --exe-version 5
(cd out && sha256sum -c SHA256SUMS-darwin)
```

两个版本号都由发版人指定。以上示例将资源版本和程序版本设为 5。新程序需使用更大的程序版本。只更新网页时保留原程序并提高资源版本，避免为同一个程序版本重新编译出不同的文件。

| 设备 | 玩家解压的包 | 供发版工具读取的程序 |
| --- | --- | --- |
| Apple 芯片 | `out/PokerVerify-darwin-arm64.zip` | `out/PokerVerify-darwin-arm64` |
| Intel | `out/PokerVerify-darwin-amd64.zip` | `out/PokerVerify-darwin-amd64` |

两个 ZIP 都带有 `PokerVerify.app`、说明和依赖许可证。脚本使用 Go 内部链接器与 Wails 的 `production,purego` 标签，关闭 CGO。Linux 上可校验 Mach-O 架构、资源与公钥嵌入、plist、ZIP 文件内容与执行权限。包声明最低 macOS 12.3，以便使用[原生对话框](https://webkit.org/blog/12445/new-webkit-features-in-safari-15-4/)。登录和牌桌样式依赖 [Tailwind CSS 4 支持的浏览器](https://tailwindcss.com/docs/compatibility)，请将系统 WebKit 更新到 Safari 16.4 或更高版本。实际兼容性需在对应系统测试。

Apple 芯片版包含 Go 链接器生成的临时签名。当前两个包均未使用 Apple Developer ID 签名，也未提交 Apple 公证。从网络获得的包可能被 macOS 拦截。公开分发前请按 [Apple 的公证要求](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) 处理。当前增量更新下载 Mach-O 文件并在本机生成应用元数据。如果改为分发经过 Apple 签名的完整应用，更新流程还需保留完整签名资源并验证更新后的应用包。

## 本机验证

1. 用 Finder 在独立测试账号下解压并打开正确架构的应用。检查首次绑定可输入、粘贴和修正账号及 32 位十六进制密钥。输入可见，请只用测试凭据。取消应退出首次启动。
2. 登录页只需输入密码。首次登录成功后重新打开，验证无需重复绑定。选择「换账号或密钥」再取消，应保留原账号。新账号密码错误不得替换原绑定。
3. 在独立测试环境下验证相应架构的更新。下载时不能提前重启，点击确认后应重新打开新版窗口并要求输入密码。关闭窗口后应退出应用。登录页可用后再确认新版成为活动版本。
4. 更新版存放在 `~/Library/Application Support/PokerVerify/Desktop/releases/`。原始应用保持不变。更新确认使用 AppKit 的 [stop(_:)](https://developer.apple.com/documentation/appkit/nsapplication/stop(_:)) 和唤醒事件，让控制权返回 Go 并重新核验候选程序。普通退出使用系统原有行为。

上述 Finder、AppKit、WKWebView 和真实更新接力步骤需要 macOS 图形环境。交叉构建不会执行这些步骤。
