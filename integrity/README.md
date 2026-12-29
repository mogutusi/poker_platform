# 扑克登录页核验 · Windows x64

这是试运营版本的核验基准。只有使用同一份构建产物的站点才能通过。请从 GitHub 的 `mogutusi/poker_platform` 仓库 `develop` 分支获取本说明和工具，勿使用游戏网页提供的替代文件。

<!-- build start -->
- 构建号 `Uxw2F-8kC-SBzM55EHoMc`
- 有效期从 `2026-12-29T07:08:31.160Z` 到 `2027-01-05T07:08:31.160Z`，时间均为 UTC
- 登录页 `GET /`，HTML 共 225874 字节，SHA-256 如下

```text
27f98e018800348b975a6506a269ef4688318a60cccc70fbfee5a77f303b2ac5
```
<!-- build end -->

## 在 Windows 上使用

**用过旧版的玩家请换包一次。** 旧版程序的更新地址已变更。请先打完当前牌局，离桌并退出登录，关闭旧启动器，再按下列步骤下载新版并解压到新文件夹。以后使用新文件夹里的 `Start.cmd`。只替换 `login.json` 无法更新程序内的地址。

1. 从本分支下载 [Windows x64 压缩包](https://github.com/mogutusi/poker_platform/raw/refs/heads/develop/dist/PokerVerify-windows-amd64.zip) 和 [校验和](https://github.com/mogutusi/poker_platform/blob/develop/integrity/SHA256SUMS)。在 PowerShell 运行 `Get-FileHash -Algorithm SHA256 .\PokerVerify-windows-amd64.zip`，与 GitHub 显示的压缩包摘要比较。文件未经 Authenticode 签名，来源不明或不一致时请停止。
2. 全部解压后双击 `Start.cmd`。首次输入群内确认的完整站点地址（含协议和端口）。通过核验后会在 `%APPDATA%\PokerVerify\site.txt` 保存地址。以后双击即可，更换地址用 `ChangeSite.cmd`。启动器不需要你的账号、密码或密钥。
3. 等待浏览器自动打开，仅在启动器显示的本机地址（默认 `http://127.0.0.1:19691/`）登录。首次使用这个地址时需重新输入密钥。保留启动器窗口，退出游戏后关闭。未通过、端口被占用或地址不匹配时不要输入凭据。只在自己的可信设备使用，其他本机程序也可能占用该端口。
4. `Start.cmd` 优先使用随包清单。清单过期或登录页面的长度、摘要与随包版本不符时，它会通过 GitHub API 从 `develop` 分支获取有效清单并重新核验。此时需要网络可访问该仓库。获取或验证失败时不要继续登录，先核对站点地址和最新发布说明。直接运行 EXE 默认使用线上清单。

启动时先核验登录页和其中固定的资源清单摘要，浏览器拿到本机已核验的同一份 HTML。脚本、样式、页面和 Next.js 路由数据会在使用前分别核验，长度或 SHA-256 不一致就拒绝该文件。程序在启动和提交新登录时检查有效期，已开始的牌局不因清单到期被中断。

## 只核对登录页

在解压目录打开 PowerShell，以下命令核对有效期和登录页后退出，不打开浏览器。

```powershell
$site = (Read-Host 'Site URL').TrimEnd('/')
.\PokerVerify-windows-amd64.exe -url $site -manifest .\login.json -html-only
```

也能用 Windows 自带工具独立计算。先在本页确认有效期，再核对下方输出的字节数和摘要。直接对 HTTP 响应正文计算 SHA-256，保留空格和换行。不要用浏览器另存、复制页面源码、转成文本或对渲染后的 DOM 计算。

```powershell
$site = (Read-Host 'Site URL').TrimEnd('/')
$status = curl.exe --silent --show-error --fail --max-time 30 -H 'Accept-Encoding: identity' -o .\login.html -w '%{http_code}' "$site/"
if ($LASTEXITCODE -ne 0 -or $status -ne '200') { throw 'Download failed' }
(Get-Item -LiteralPath .\login.html).Length
(Get-FileHash -Algorithm SHA256 -LiteralPath .\login.html).Hash.ToLowerInvariant()
```

手动核验只覆盖这次下载的 HTML。直接打开远程地址会重新发请求，外部 JS 也可能发生变化。日常登录请用启动器。HTTP 仍会暴露站点、请求路径、登录名和会话标识等信息。页面校验无法证明远程主机身份，无法阻止断网或转发。请保护好 GitHub 账号、发布设备和本机环境。

## 登录页如何绑定后续文件

登录页 HTML 的 `<head>` 开头有一项 `poker-resources-sha256`。其值覆盖本次构建号和除登录 HTML 自身以外的全部清单条目，包括根路由的 RSC 数据。登录 HTML 再单独计算 SHA-256。这样只需信任一个入口摘要便能约束整套静态文件。清单上的生效和过期时间由独立的发布渠道提供，不计入资源摘要。延长同一受信构建的有效期无需改动已部署页面。

下面是可复核的 Python 计算过程，在解压目录运行。文件顺序使用 `login.json` 中的原顺序。启动器会比较摘要，并对实际下载的文件逐一核验。直接打开远程网页时浏览器不会替你执行这一步。

```python
import hashlib
import json
from pathlib import Path

m = json.loads(Path("login.json").read_bytes())
h = hashlib.sha256(f"poker-resources-v1\n{m['build']}\n".encode())
for e in m["entries"]:
    if (e["path"], e["type"]) == ("/", "html"):
        continue
    h.update("{type}\t{path}\t{size}\t{sha256}\n".format(**e).encode())
print(h.hexdigest())
```

## 维护与复核

[清单](https://github.com/mogutusi/poker_platform/blob/develop/integrity/login.json) 包含同一版本的静态资源。`develop` 分支同时提供 Go 源码和清单生成脚本。可在 `tools/loginverify` 下用 Go 运行 `go test ./...` 和 `go vet ./...`。发布用 Go 1.26.1，Windows PowerShell 构建命令如下。

```powershell
$env:GOOS = 'windows'
$env:GOARCH = 'amd64'
$env:CGO_ENABLED = '0'
go build -buildvcs=false -trimpath -ldflags="-s -w" -o PokerVerify-windows-amd64.exe .
```

发布方在完整项目的 `frontend` 目录执行一次 `npm run build`，随后执行 `npm run integrity -- --valid-days 7`。只从受信构建目录生成清单，部署同一份 `.next` 和 `public`。将 Windows EXE 放在项目根目录的 `dist/` 内，在根目录执行 `python3 integrity/package_windows.py` 更新核验说明、压缩包和校验和。部署验证时用 `-check-only` 取代 `-html-only` 来核对所有条目。

每次重新构建或到期前都要重新确认版本，将 `integrity/login.json`、`integrity/README.md`、`integrity/SHA256SUMS`、`dist/PokerVerify-windows-amd64.zip` 一起发布到 `develop`。启动器自动更新需要能匿名读取该分支的清单。不要根据未经核验的 HTTP 下载内容更新信任基准。
