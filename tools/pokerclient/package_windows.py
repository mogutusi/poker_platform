"""Package a Windows desktop release from stage.py's verified bundle and public pins."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
EXE = "PokerVerify.exe"
ZIP = "PokerVerify-windows-amd64.zip"
GUIDE = "玩家使用手册.txt"
ENV = dict(os.environ, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0", GOWORK="off")
FLAGS = ["-mod=readonly", "-tags=production", "-buildvcs=false", "-trimpath"]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def public_pin(name, pattern):
    path = HERE / "pins" / name
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError(f"Missing regular public pin: {name}")
    text = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(pattern, text):
        raise ValueError(f"Invalid public pin: {name}")
    return text


def verify_bundle():
    bundle = HERE / "bundle"
    if bundle.is_symlink() or any(p.is_symlink() or not p.is_file() for p in bundle.iterdir()):
        raise ValueError("Bundle must contain only regular files")
    raw = (bundle / "login.json").read_bytes()
    manifest = json.loads(raw)
    if manifest["version"] != 2 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", manifest["build"]):
        raise ValueError("Invalid desktop manifest")
    objects = {"login.json": raw}
    for entry in manifest["entries"]:
        digest = entry["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid object name")
        body = (bundle / digest).read_bytes()
        if len(body) != entry["size"] or sha256(body) != digest:
            raise ValueError(f"Invalid desktop object: {digest}")
        objects[digest] = body
    if set(objects) != {p.name for p in bundle.iterdir()}:
        raise ValueError("Unexpected files in embedded bundle")
    if not all(any(method in data for data in objects.values())
               for method in (b"main.Client.Login", b"main.Client.Rebind", b"main.Client.Restart", b"poker:updating")):
        raise ValueError("Missing desktop frontend. Run stage.py first.")
    return manifest["build"], objects


def licences():
    def go(*args):
        return subprocess.check_output(["go", *args], cwd=HERE, env=ENV, text=True).strip()

    root = Path(go("env", "GOROOT"))
    files = {"licenses/Go.txt": (root / "LICENSE").read_bytes()}
    template = "{{with .Module}}{{if not .Main}}{{.Path}} {{.Dir}}{{end}}{{end}}"
    for line in sorted(set(go("list", *FLAGS, "-deps", "-f", template, ".").splitlines())):
        module, path = line.split(" ", 1)
        licence = Path(path) / "LICENSE"
        if not licence.is_file():
            licence = Path(path) / "LICENSE.txt"
        files["licenses/" + module.replace("/", "-") + ".txt"] = licence.read_bytes()
    return files


def check_executable(data):
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    # AMD64 PE32+ executable, console subsystem (3), not a DLL.
    if (data[:2] != b"MZ" or data[pe:pe+6] != b"PE\0\0\x64\x86"
            or struct.unpack_from("<H", data, pe + 22)[0] & 0x2002 != 2
            or data[pe+24:pe+26] != b"\x0b\x02" or data[pe+92:pe+94] != b"\x03\x00"):
        raise ValueError("Invalid Windows console executable")


def crlf(text):
    return text.replace("\n", "\r\n").encode("utf-8")


def command():
    return crlf(f'''@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0{EXE}"
set "status=%errorlevel%"
if not "%status%"=="0" pause
exit /b %status%
''')


def instructions(build, seq, version):
    return f"""德州扑克 · Windows 64 位客户端

1. 退出旧版，将 {ZIP} 完整解压到新文件夹，双击 Start.cmd。游戏期间请保留控制台。
2. 如提示绑定，请在控制台输入账号和原来的 32 位 K_user。输入时密钥可见，请勿共享屏幕或发送截图。
3. 在游戏窗口核对账号并输入密码。首次登录成功后，本机会加密保存密钥。以后启动只需输入密码。
4. 更换账号或密钥时，在登录页点「换账号或密钥」，按控制台提示操作。留空按回车可取消。
5. 登录时若出现「正在更新」，请等校验完成。如出现「确认并重新打开游戏窗口」，点击后在新窗口重新输入密码。打牌和自动重连期间不会检查更新。

游戏窗口需要 Microsoft Edge WebView2 运行时。若出现启动错误，请保留错误提示并联系管理员。
安装包版本 {version}　资源版本 {seq}　构建号 {build}
"""


def package(out, seq, version):
    build, objects = verify_bundle()
    online = public_pin("online.pub", r"04[0-9a-f]{128}")
    release = public_pin("release.pub", r"0[23][0-9a-f]{64}")
    ldflags = (f"-s -w -X main.onlinePublic={online} -X main.releasePublic={release} "
               f"-X main.seedSequence={seq} -X main.exeVersion={version}")
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        subprocess.run(["go", "build", *FLAGS, "-ldflags", ldflags, "-o", work / EXE, "."],
                       cwd=HERE, env=ENV, check=True)
        binary = (work / EXE).read_bytes()
        check_executable(binary)
        if not all(blob in binary for blob in (*objects.values(), online.encode(), release.encode())):
            raise ValueError("Missing embedded public key or frontend file")

        # An explicit allowlist keeps signing keys, update metadata and server helpers out.
        guide = instructions(build, seq, version)
        files = {EXE: binary, "Start.cmd": command(),
                 "说明.txt": crlf(guide), **licences()}
        with ZipFile(work / ZIP, "w") as archive:
            for name, content in files.items():
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = (0o100755 if name.endswith((".exe", ".cmd")) else 0o100644) << 16
                archive.writestr(entry, content, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(work / ZIP) as archive:
            if archive.namelist() != list(files) or any(archive.read(k) != v for k, v in files.items()):
                raise ValueError("Windows package verification failed")
        checksum = sha256((work / ZIP).read_bytes())
        (work / GUIDE).write_bytes(crlf(guide + f"压缩包 SHA-256  {checksum}\n"))
        sums = f"{checksum}  {ZIP}\n{sha256(binary)}  {EXE}\n"
        (work / "SHA256SUMS").write_bytes(sums.encode("ascii"))
        for name in (EXE, ZIP, GUIDE, "SHA256SUMS"):
            (work / name).replace(out / name)
    print(build, len(objects) - 1, "verified objects")
    print(sums, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "out")
    parser.add_argument("--seq", type=int, default=1)
    parser.add_argument("--exe-version", type=int, default=1)
    args = parser.parse_args()
    if not (1 <= args.seq < 2**64 and 1 <= args.exe_version < 2**64):
        parser.error("--seq and --exe-version must be positive uint64 values")
    package(args.out.resolve(), args.seq, args.exe_version)
