# 扑克登录页核验

[下载 Windows 64 位启动器](https://raw.githubusercontent.com/mogutusi/poker_platform/develop/dist/PokerVerify-windows-amd64.zip) · [查看 SHA-256 校验值](integrity/SHA256SUMS) · [当前版本、有效期和核验说明](integrity/README.md)

启动器内置登录页、大厅、牌桌、排行榜和其他前端资源。清单有效时，打开页面不需要从游戏服务器下载脚本或图片。账号登录、实时牌局、统计数据和玩家上传的图片仍需联网。

## 快速开始

1. 下载上方 ZIP。旧版用户请在当前手牌结束后退出游戏，关闭旧启动器，将新版完整解压到新文件夹。
2. 双击 `Start.cmd`，按提示输入管理员提供的完整游戏地址。更换地址时用 `ChangeSite.cmd`。
3. 等窗口显示“内置前端已全部核验”，只在自动打开且地址与窗口一致的本机页面登录。默认地址为 `http://127.0.0.1:19691/`。若使用代理，请让 `127.0.0.1` 和 `localhost` 直连。
4. 游戏期间保留启动器窗口。离桌并退出登录后，按 `Ctrl+C` 关闭。

## 核对安装包

在下载目录打开 PowerShell，计算压缩包的 SHA-256。

```powershell
Get-FileHash -Algorithm SHA256 .\PokerVerify-windows-amd64.zip
```

结果应与[校验值文件](integrity/SHA256SUMS)中 ZIP 对应的摘要一致。若不匹配、启动器核验失败或本机地址不符，请停止登录。不要将密码或个人密钥发给他人。

启动器在打开本机端口前核对[清单](integrity/login.json)、每个文件的长度和摘要，以及登录页中固定的资源摘要。HTTP 下的前端核验无法确认游戏服务器身份，请先核实游戏地址。

清单到期后，`Start.cmd` 会从本仓库的 `develop` 分支获取有效清单。同一版资源可续期，前端换版时请重新下载完整安装包。
