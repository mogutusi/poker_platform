# 德州扑克启动器 · 内置前端 · Windows x64

启动器从本机加载登录页、大厅、牌桌和排行榜。新版清单没有固定有效期，日常启动无需连接 GitHub。版本核对、账号登录、牌局、历史统计和玩家上传的图片仍需联网。请从 GitHub 的 `mogutusi/poker_platform` 仓库 `develop` 分支获取本说明和工具，勿使用游戏网页提供的替代文件。

<!-- build start -->
- 构建号 `cxtnSAEtlVXaPRi8GFGQQ`
- 清单生成于 `2026-12-30T06:24:07.664Z`，没有固定到期日。每次启动时核对服务器签名的前端版本。
- 登录页 `GET /`，HTML 共 232216 字节，SHA-256 如下

```text
8eebc84afa5dd8146e86367bce9f68edb7b1ffc20b4d9e7679e071acedeb988d
```
<!-- build end -->

## 在 Windows 上使用

**旧版用户请重新下载。** 打完当前手牌，离桌并退出登录，关闭旧启动器，将新版解压到新文件夹。只更新 `login.json` 无法更新内置页面。

1. 从本分支下载 [Windows x64 压缩包](https://github.com/mogutusi/poker_platform/raw/refs/heads/develop/dist/PokerVerify-windows-amd64.zip) 和 [校验和](https://github.com/mogutusi/poker_platform/blob/develop/integrity/SHA256SUMS)。在 PowerShell 运行 `Get-FileHash -Algorithm SHA256 .\PokerVerify-windows-amd64.zip`，与 GitHub 显示的压缩包摘要比较。文件未经 Authenticode 签名，来源不明或不一致时请停止。
2. 全部解压后双击 `Start.cmd`。首次输入群内确认的完整站点地址（含协议和端口）。请仔细核对游戏服务器地址，启动后会在 `%APPDATA%\PokerVerify\site.txt` 保存地址。以后双击即可，更换地址用 `ChangeSite.cmd`。启动器不需要你的账号、密码或密钥。
3. 等待浏览器自动打开，仅在启动器显示的本机地址（默认 `http://127.0.0.1:19691/`）登录。首次使用这个地址时需重新输入密钥。保留启动器窗口，退出游戏后关闭。未通过、端口被占用或地址不匹配时不要输入凭据。只在自己的可信设备使用，其他本机程序也可能占用该端口。
4. 看到“内置前端已全部核验”后再登录。如果浏览器提示本机拒绝连接，先确认启动器窗口仍在运行，并让代理直连 `127.0.0.1` 和 `localhost`。
5. 版本一致就能继续使用。若提示前端版本不一致，请下载最新完整 ZIP。若无法连接版本服务或核验失败，请检查地址和网络后重试，仍失败时联系管理员。

新版用登录密码在浏览器本地加密保存 `K_user`。继续使用原浏览器和同一本机地址，每个账号登录成功后会迁移自己的旧记录。如需在别处改密后登录，先填当前密码，再选“用旧密码解锁”，输入本机上次保存密钥时的密码。若忘记旧密码，请点“换一把 K_user 密钥”重新填写管理员发放的密钥。请另行保管好密钥，共用设备上先“忘记此设备”再退出。

## 启动时如何核对版本

每次启动先核对内置文件的长度、SHA-256 和登录页固定的资源摘要。当前版本共 149 项。核验通过后，启动器生成一次性随机数，向指定游戏站点的 `/client/version` 请求前端版本。独立的版本服务读取线上清单，对本次随机数、前端构建号和登录页 SHA-256 一起签名。

启动器用内置公钥验证 Ed25519 签名，核对随机数和本机版本。全部通过后才打开本机端口。核对失败会停止启动，程序不会从游戏站点补下载页面文件。版本检查只在启动时执行，不会打断正在进行的牌局。签名只保护这次版本核对，不能替代 HTTPS，也无法确认后续 HTTP 连接的对端身份。

## 可选的远程站点核验

以下命令专用于检查远程站点，日常游戏无需执行。`-html-only` 请求服务器上的登录页，`-check-only` 下载并核验指定清单中的所有条目。两种检查均不会用内置文件替代远程响应。

在解压目录打开 PowerShell，以下命令按随包清单核对登录页后退出，不打开浏览器。

```powershell
$site = (Read-Host 'Site URL').TrimEnd('/')
.\PokerVerify-windows-amd64.exe -url $site -manifest .\login.json -html-only
```

也能用 Windows 自带工具独立计算。将下方输出的字节数和摘要与本页顶部的记录比较。直接对 HTTP 响应正文计算 SHA-256，保留空格和换行。不要用浏览器另存、复制页面源码、转成文本或对渲染后的 DOM 计算。

```powershell
$site = (Read-Host 'Site URL').TrimEnd('/')
$status = curl.exe --silent --show-error --fail --max-time 30 -H 'Accept-Encoding: identity' -o .\login.html -w '%{http_code}' "$site/"
if ($LASTEXITCODE -ne 0 -or $status -ne '200') { throw 'Download failed' }
(Get-Item -LiteralPath .\login.html).Length
(Get-FileHash -Algorithm SHA256 -LiteralPath .\login.html).Hash.ToLowerInvariant()
```

手动核验只覆盖这次下载的 HTML。直接打开远程地址会重新发请求，外部 JS 也可能发生变化。日常登录请用启动器。HTTP 仍会暴露站点、请求路径、登录名和会话标识等信息。页面校验无法证明远程主机身份，无法阻止断网或转发。请保护好 GitHub 账号、发布设备和本机环境。

## 登录页如何绑定后续文件

登录页 HTML 的 `<head>` 开头有一项 `poker-resources-sha256`。其值覆盖本次构建号和除登录 HTML 自身以外的全部清单条目，包括根路由的 RSC 数据。登录 HTML 再单独计算 SHA-256。这样只需信任一个入口摘要便能约束整套静态文件。v2 清单保留 `issued_at` 记录生成时间，该字段不参与资源摘要和版本比较。

下面是可复核的 Python 计算过程，在解压目录运行。文件顺序使用 `login.json` 中的原顺序。启动器会比较摘要并逐一核验内置文件。直接打开远程网页时浏览器不会替你执行这一步。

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

[清单](https://github.com/mogutusi/poker_platform/blob/develop/integrity/login.json) 包含同一版本的静态资源。`develop` 分支同时提供 Go 源码和清单生成脚本。可在 `tools/loginverify` 下用 Go 运行 `go test ./...` 和 `go vet ./...`。本次使用 Go 1.26.1 构建。普通的 `go build` 仅生成远程核验工具。

发布新前端时，在项目根目录执行以下命令。若只更新启动器，保留与线上清单一致的 `.next` 和 `public`，复用同一份 v2 清单，直接运行最后一行。

```sh
cd frontend
npm run build
npm run integrity
cd ..
python3 integrity/package_windows.py
```

打包脚本复用站点导出时的清单检查，将清单和通过核验的公开资源放入临时构建目录。验证公钥由 `tools/loginverify/version.go` 中的 `releaseVersionKey` 提供。脚本以 `bundled` 标签编译 Windows x64 EXE，并更新 ZIP、说明和校验和。ZIP 内的 `login.json` 方便独立复核，正常启动无需读取外部资源文件。

部署前端时，将同一构建的网页文件与清单一起切换，并核对线上版本服务返回的构建号和登录页摘要。仅更新游戏后端时可沿用现有前端清单。将 `integrity/login.json`、`integrity/README.md`、`integrity/SHA256SUMS`、`dist/PokerVerify-windows-amd64.zip` 一起发布到 `develop`。签名私钥仅保存在版本服务端，禁止打包或入库。
