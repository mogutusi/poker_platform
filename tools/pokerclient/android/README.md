# Android 构建与验证

在 `tools/pokerclient` 目录执行。使用与桌面版相同的已暂存 `bundle/` 和 `pins/*.pub`。脚本会先核对前端清单、文件哈希和桌面桥入口，再从项目固定的 Wails v3.2.0 模块解出临时 Android 工程。无需 Android Studio。

## 正式 ARM64 安装包

构建机为 Linux x86_64，需要项目 Go 工具链、Python 3.9+、JDK、Android SDK Platform 36、Build Tools 36.0.0 和 NDK 26.3.11579264。SDK 默认为 `~/Android/Sdk`，也可设置 `ANDROID_HOME` 和 `ANDROID_NDK_HOME`。首次构建需获取 Gradle 9.2.1 及 AndroidX 依赖。

```sh
python3 -B android/build.py --seq 5 --exe-version 5
```

只有首次建立签名身份时添加 `--init-signing-key`。脚本使用仓库外的 `~/.local/share/pokerclient/android-signing/`，不会用调试密钥替代缺失的正式密钥。请将该目录中的密钥库与口令一起加密离线备份。丢失原密钥会导致无法覆盖安装。生成的 APK 位于 `out/PokerVerify-android-arm64.apk`，包名为 `org.poker.client`。

每次发布新 APK 都需增大 `--exe-version`，它同时决定 APK 的 `versionCode` 和 Go 的客户端版本。`--seq` 是同次发布的签名清单序号。脚本在写入最终文件前检测 APK 签名、签名证书指纹、ABI、版本、调试标记、对齐、JNI 导出、内置公钥和前端内容。

游戏发布签名验证由 Go 完成。玩家确认安装后，Android 原生层还会核对包名、APK 签名证书和更高的版本号。首次安装更新可能要在系统设置中允许此应用安装软件，随后返回游戏再次点确认。系统安装器负责最终确认。应用仅向它提供私有缓存中待安装 APK 的临时只读授权。

## 仅限本地模拟器

以下流程由 `emulator_smoke.py` 在 `out/emulator/` 生成隔离的临时测试密钥，用独立 SQLite 数据库启动开发服务。模拟器包名为 `org.poker.client.emulator`，另用独立测试签名，Go 平台名为 `android-amd64`。正式构建拒绝替换站点或公钥目录。

```sh
python3 -B emulator_smoke.py init
python3 -B android/build.py --seq 5 --exe-version 5 --abi x86_64 \
  --site http://127.0.0.1:19795 --pins out/emulator
python3 -B emulator_smoke.py publish --seq 5
adb -e reverse tcp:19795 tcp:19795
adb -e install -r out/PokerVerify-android-x86_64.apk
python3 -B emulator_smoke.py serve
# 在另一个终端执行
adb -e shell am start -n org.poker.client.emulator/com.wails.app.MainActivity
```

验证覆盖安装时保持服务运行，提高两个版本号，重新构建模拟器 APK，再运行相同序号的 publish。每个发布目录只写一次。打开已安装的旧应用提交登录，检查是否收到更新。结束后停止本地服务并运行 `adb -e reverse --remove tcp:19795`。

首次绑定与重绑使用原生对话框。个人密钥输入可见，窗口禁止系统截图。只在原生对话框中填写本地测试凭据，勿将个人密钥写入命令行、截图或测试日志。取消首次绑定应关闭 Activity，重开后可以重新输入。取消重绑应保留原账号。验证更新时应检查下载和等待确认期间的返回手势、系统安装取消后的重试，以及升级后保留本机绑定。
