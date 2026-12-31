# 德州扑克 · 试运营客户端

[安装包校验](integrity/README.md) · [Windows 校验值](integrity/SHA256SUMS) · [Mac 和 Android 校验值](integrity/SHA256SUMS-native)

| 设备 | 安装包 | 首次启动 |
| --- | --- | --- |
| Windows x64 | [ZIP](dist/PokerVerify-windows-amd64.zip) | 完整解压后双击 `Start.cmd`，保留控制台 |
| Mac，Apple 芯片 | [测试 ZIP](dist/PokerVerify-darwin-arm64.zip) | 解压后打开 `PokerVerify.app` |
| Mac，Intel 处理器 | [测试 ZIP](dist/PokerVerify-darwin-amd64.zip) | 解压后打开 `PokerVerify.app` |
| Android，64 位 ARM | [测试 APK](dist/PokerVerify-android-arm64.apk) | 安装后打开「德州扑克」 |

试运营服使用独立游戏窗口，旧浏览器登录已停用。只使用管理员发布的安装包。首次输入密钥时可以看见完整内容，请避免共享屏幕。每台设备首次登录成功后单独保存加密绑定。

## Mac 和 Android

首次打开时在系统原生窗口输入账号和管理员私发的 32 位十六进制 `K_user`，再到游戏登录页输入密码。下次只需输入密码。在登录页点「换账号或密钥」可重新绑定。取消或登录失败会保留原绑定。

更新只在登录时检查。页面更新完成后会重新载入。程序更新完成后，Mac 点确认重新打开窗口，Android 点「确认并安装新版」并按系统提示安装，再打开游戏。取消系统安装后可回到原弹窗重试。请保留旧应用和数据，避免清除已保存的绑定。

Mac 包尚未使用 Apple Developer ID 签名或公证，系统可能阻止打开。遇到阻止请联系管理员。Mac 需要支持当前页面的系统 WebKit，安卓请保持系统 WebView 更新。

## Windows

Windows 需要 Microsoft Edge WebView2 运行时。

1. 双击 `Start.cmd`，游戏期间保留控制台。
2. 首次启动在控制台填写账号，粘贴管理员私发的原 32 位十六进制 `K_user` 后按回车。输入时可查看和修改完整密钥，请避免共享屏幕。
3. 在独立游戏窗口核对账号并输入密码。若发现新版，游戏窗口会显示「正在更新」。需要重启时，原弹窗会在校验成功后显示「确认并重新打开游戏窗口」。点击后保留控制台，在新窗口重新输入密码。游戏期间和自动重连时不会检查更新。
4. 换账号或密钥时，在登录页点「换账号或密钥」，再回到控制台输入。留空按回车可取消。新账号登录成功后才会替换原来的绑定。
5. 结束游戏时，先离桌并退出登录，再关闭游戏窗口。

旧浏览器的记录不会自动导入。登录成功后，本机使用游戏密码加密保存密钥。在别处改过密码导致本机无法解锁时，请重新绑定。请使用个人设备，不要把密码、密钥或凭据截图发给他人。

## 核对安装包

在下载目录打开 PowerShell，计算压缩包摘要，与管理员提供的校验值核对。

```powershell
Get-FileHash -Algorithm SHA256 .\PokerVerify-windows-amd64.zip
```

若摘要不符，请停止使用。初次安装需要可信来源，更新签名只用于验证后续发布。开发和部署细节见[客户端说明](tools/pokerclient/README.md)。
