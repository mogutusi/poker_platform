# 客户端核验

## Mac 和 Android 测试包

[安装包及清单的 SHA-256](SHA256SUMS-native) · [内置页面清单](login-native.json)

Mac Apple 芯片版、Mac Intel 版和 Android ARM64 版使用程序版本 5，资源序号 5，构建号 `o2FYDnUWgBnixJtlIJECf`，共 150 项资源。Windows 仍使用原版 149 项资源。在仓库根目录运行 `sha256sum -c integrity/SHA256SUMS-native` 可核对两个 ZIP、一个 APK 和对应清单。

Android 正式包名为 `org.poker.client`，签名证书的 SHA-256 为 `f896aeb0bfc3f496ffc989a5063b177a3f019b6ace30a7fbd4439660b73a34ae`。Mac 包没有 Apple Developer ID 签名或公证。项目的 SM2 发布签名用于客户端在线更新。

## Windows

[离线安装包](../dist/PokerVerify-windows-amd64.zip) · [SHA-256 校验值](SHA256SUMS) · [使用说明](../README.md) · [桌面构建和发布](../tools/pokerclient/README.md)

本目录的 [login.json](login.json) 是 Windows 客户端内置前端的内容清单。程序启动时逐项检查大小和 SHA-256。只替换清单无法升级客户端。

<!-- build start -->
- 桌面构建号 `OvgkVqE_LGSPCMqw5A0oV`
- Windows x64 程序版本 5，资源序号 5，共 149 个对象。
- 首页 HTML 的 SHA-256 为 `ea190a7483fd54389d052001673b90a6a01290a7fe26fb99ac2ea81d1251f7a0`。
<!-- build end -->

首次安装请通过可信渠道核对完整 ZIP。Windows 可执行文件未做 Authenticode 签名。在线认证和更新验证分别使用独立的 SM2 公钥。启动认证成功后，Go 核对发布签名和版本，再按摘要补齐缺失资源。

桌面程序由 `tools/pokerclient/package_windows.py` 构建。本目录中的历史打包脚本和 `tools/loginverify` 对应旧版系统浏览器方案，不能用于发布当前客户端。
