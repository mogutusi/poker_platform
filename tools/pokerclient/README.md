# Wails 客户端 · 方案 B

正式入口是本目录。旧版 `tools/loginverify`、离线验证程序以及系统浏览器页面不参与这条登录链路。

## 三端共用流程

Windows 使用 WebView2 和控制台。Mac 使用 WKWebView 与 AppKit 原生输入框。Android 使用系统 WebView 和 Android 原生对话框。两端都保留独立登录页，账号和密钥绑定独立于网页。Mac 凭据存放在 `~/Library/Application Support/PokerVerify/Desktop`，Android 使用应用私有文件目录。更新缓存按目标架构分开，Mac 的两种架构共享本机账号绑定。

各端使用同一个游戏服务和原有账号。登录成功后，只有游戏会话密钥进入页面。长期凭据与引导密钥保留在 Go 中。前端仍负责牌局加密、重连和媒体，Go 负责实际网络连接和路由限制。

## 从 Windows 的 Start.cmd 到牌桌

1. 程序核对内置或已签名更新的前端对象。第一次运行在控制台输入账号和原 32 位十六进制 K_user，输入时可在提示符后查看和修改完整密钥，按回车后程序会尝试擦除密钥。更换账号或密钥时，在登录页点「换账号或密钥」，回到控制台输入。留空按回车可取消，验证失败不会替换之前的记录。
2. 独立 WebView2 加载本地页面。登录页只显示已绑定的账号并接收密码。Windows 正式版本不开本机 HTTP 服务。Wails 的 `server` 构建标签仅用于 Linux 回环测试。
3. Go 使用本次输入的游戏密码解锁 `%LOCALAPPDATA%\PokerVerify\Desktop\vault.bin`。首次成功登录后才创建该文件。Argon2id 采用 32 MiB、3 次迭代、并行度 1，SM4-GCM 认证版本、站点和账号。无 DPAPI、无自动解锁、无网页金库迁移。
4. Go 通过原站点 `http://mogutusi.ddns.net:18443` 发出 `POST /client/bootstrap/v1/open`。账号、时间、随机数、临时公钥和 HMAC-SM3 认证码在外层可见。服务端先核对用户密钥、轮换、时效和重放，再启动受限的本地 `boothelper`。临时 ECDH 使用 SM2 曲线，服务端 SM2 签名覆盖双方临时公钥及本次请求上下文。K_boot 只存在于握手双方，握手使用项目自定义协议，尚无独立安全审计。
5. 响应中的版本信息和本版静态文件解密钥匙受 K_boot 派生密钥保护。客户端用另一把固定的 SM2 发布公钥验证签名、版本、程序摘要和前端清单。更新在远端密码验证之前执行。只取缺失的前端对象，新版 EXE 采用完整压缩密文。新进程加载页面并通过 Profile 调用确认后才提交候选 EXE。页面或程序更新后需要重新输入密码。
6. `POST /client/bootstrap/v1/login` 发送引导编号及加密登录帧。服务端仅消费一次有效登录帧，沿用现有密码校验、限流和封禁规则。双方从 K_boot 和新会话编号派生 K_game。远端登录响应中没有游戏密钥，服务端保留现有会话、验证和撤销机制。
7. Go 经 Wails 将 K_game、会话编号、过期策略、轮换提示交给页面。JS 继续做 WS 重连证明、序号、游戏加密、REST 和媒体加解密。Go 只向固定站点传输限定路由的信封以及 WS 二进制数据。受控前端仍可接触密码、K_game 和牌面。公网 HTTP 暴露站点、路径及流量特征。

## 重启与绑定

从第 3 版开始，客户端在登录时只排队等待升级。旧窗口退出并释放登录状态后，父进程复核签名和程序摘要、启动新版并等待它退出，保留控制台。通过第 1、2 版拉起的缓存程序会单独打开控制台，避免旧启动脚本退出干扰输入。新登录页未就绪时仍保留上一版。

从第 5 版开始，Go 核验发布签名并发现新版时才发出 `poker:updating`，无需计算或传输下载进度。登录页清空密码框并显示「正在更新」。程序下载及校验完成后，同一个弹窗显示「确认并重新打开游戏窗口」。单独更新页面时只刷新登录页。更新失败会解除窗口限制，在登录页提示重试。

按 Esc、点遮罩、点窗口关闭按钮或按 Alt+F4 都不能跳过确认。刷新仍会恢复待确认弹窗，强制终止也不算确认。更新界面由发起升级的版本决定。第 3 版自动重开，第 4 版在下载完成后弹窗，第 5 版起从下载到确认都使用同一弹窗。

更新只在提交登录时检查。已登录的客户端继续使用内存中的页面和会话，牌局、普通断线重连都不请求更新。会话失效或重新打开客户端后需要完整登录，届时会检查更新。仅发布兼容的客户端时，保持游戏和入口服务运行，先预置新版本再原子切换。部署脚本保留上个版本的密文下载目录，供已拿到旧清单的客户端完成下载。涉及不兼容的接口或后端重启时，先等玩家离桌再切换。

首次绑定或换绑遇到 EXE 更新时，旧进程在验证服务器和新版本后，用本次输入的密码加密暂存 `pending.bin`。新进程在 30 分钟内可恢复这条记录，需要再次输入同一密码。此时密码尚未经服务器核验。若第一次输错了密码，点「换账号或密钥」重新绑定。登录成功才会替换 `vault.bin`、移除暂存。超时后再启动会忽略过期记录，恢复原绑定。第 1、2 版尚无暂存功能，旧版本中未完成登录的用户升级时可能需要再填一次密钥。

## 构建与测试

另见 [Mac 双架构打包和验收](mac/README.md)、[Android 构建与模拟器联调](android/README.md)。三个平台共用 `stage.py` 的页面。Windows V5 已经发出，首次扩展时保留其原始安装包和签名，另两端使用带移动端布局与系统安装提示的页面。

使用本仓库的 Go 版本、frontend/node_modules、service/.venv，以下命令在 `tools/pokerclient` 执行。`stage.py` 在临时副本里构建 `NEXT_PUBLIC_POKER_DESKTOP=1`，不会替换网页构建目录。重新构建 Next 会产生新构建号，不能把不同产物当作同一版本发布。

```sh
python3 -B stage.py
CGO_ENABLED=0 go test -tags=production,server ./...
go test -race -tags=production,server,purego ./...
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go vet -tags=production ./...
python3 -B package_windows.py --seq 5 --exe-version 5
python3 -B smoke.py
```

`smoke.py` 用临时服务密钥、临时发布签名、SQLite 与伪终端进行联调。发出底牌后切换版本、断线重连并继续下注，再用新账号验证下载失败重试和同一弹窗切换到重启确认。需要 Linux、Playwright Chromium 及可用中文字体，必要时指定 `PLAYWRIGHT_BROWSERS_PATH` 和 `FONTCONFIG_FILE`。它会在 `out/` 里生成登录页、大厅、牌桌和弹窗两种状态的截图。原生 WebView2 的窗口行为及 EXE 替换需在 Windows 验收。

## 多平台发版

先将上一次构建的 `out/live` 和 `out/catalog` 归档到私有目录。运行下文的 Windows 发布命令生成新的 `out/live`。将 Mac 的两个原始可执行文件和已签名的正式 ARM64 APK 放在 `out/`。只更前端时复用已发布的程序和各自的程序版本号，新程序同时提高程序版本和资源序号。Android 覆盖安装要求同一签名身份。

```sh
python3 -B catalog.py --windows out/live --key "$RELEASE_KEY" --mac-version "$MAC_VERSION" --android-version "$ANDROID_VERSION" --output out/catalog
POKER_CHECK_DESKTOP=catalog go test -count=1 -v ./internal/release -run TestStagedWindows
```

顶层保留 Windows 原签名信封，旧版会忽略额外的 `platforms` 字段。每个平台只接受自身目标的 SM2 签名描述符，并核对本机程序摘要。各目标的密文对象名互相隔离，服务入口仍是 `/client/releases/<seq>/<id>.bin`。私有清单通过已有的加密握手返回。即使页面对象内容相同，不同目标的密文也不能互换。

首次给现有 Windows 版本增加平台时，`sudo python3 -B deploy.py --add-platforms` 仅允许原始 Windows 清单完全一致且尚未扩展过的版本。先安装密文对象，再原子替换私有清单。此操作不重启服务。下一次正常全平台发版用默认预置命令，并在切换前后运行下方的检查。

## 发版与服务

- 初次设置分别使用 `go run ./cmd/boothelper -keygen <服务器密钥路径>` 和 `go run ./cmd/publish -keygen -key <发布密钥路径>`，标准输出分别为 `pins/online.pub`、`pins/release.pub` 的公钥。已发版后不能随意替换这两个信任根。私钥保存在仓库外，发布私钥不交给游戏服务。机器完全失陷时，这种同机隔离无法保护发布权限。
- 将 `go build -trimpath -buildvcs=false -o out/boothelper ./cmd/boothelper` 的产物随服务预置。正式发布使用 `go run ./cmd/publish -key <发布私钥路径> -seq <递增序号> -exe-version <程序版本> -bundle bundle -exe out/PokerVerify.exe -out out/live`。输出目录必须是新目录。更新前端而不更换 EXE 时，只增大资源序号并复用旧 EXE 的原始字节。重编 EXE 须同时递增两个版本。
- 默认运行 `deploy.py` 只预置目录，不切换流量。它复用试运营部署工具并使用本目录的 `edge.conf`。多平台仅公开 `out/catalog/public/` 的静态密文。`metadata.json` 包含各平台解密钥匙，必须只读提供给游戏服务。`boothelper` 通过私有标准输入输出管道接收或返回秘密，不能把其输出直接作为 HTTP 回包。
- 试运营服单进程，`POKER_BOOTSTRAP_ONLY=1`。`POKER_BOOTSTRAP_HELPER`、`POKER_BOOTSTRAP_RELEASE` 分别指向当前服务目录下的 `boothelper` 和 `metadata.json`，`POKER_BOOTSTRAP_KEY` 指向单独的服务端密钥文件。服务和边缘入口均停用 `/user/login`。原有 `/client/version` 仍提供版本查询，桌面启动认证使用独立的 SM2 密钥。
- 在授权的试运营主机上使用 `POKER_CHECK_DESKTOP=staged go test -count=1 -v ./internal/release -run TestStagedWindows` 检查预置版本。切换后改用 `active`，从实际 LAN 边缘入口检查全部密文和签名。仅用一次性测试凭据在本机调用 helper，绝不读取真实玩家凭据。上线前后同时核对服务就绪、账务及日志队列。
