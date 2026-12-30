"""Package the local trusted build. No network, signing or repository writes outside release files."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from service.deploy.export_verified import verified_files


DIST = ROOT / "dist"
INTEGRITY = ROOT / "integrity"
EXE = "PokerVerify-windows-amd64.exe"
ZIP = "PokerVerify-windows-amd64.zip"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def stage_launcher(directory, raw):
    # Keep generated files out of the source tree. Only the manifest and its
    # verified contents can enter the embedded filesystem.
    source = ROOT / "tools/loginverify"
    for path in [source / "go.mod", *source.glob("*.go")]:
        shutil.copyfile(path, directory / path.name)
    shared = directory / "internal/version"
    shared.mkdir(parents=True)
    shutil.copyfile(source / "internal/version/version.go", shared / "version.go")
    bundle = directory / "bundle"
    bundle.mkdir()
    (bundle / "login.json").write_bytes(raw)
    for entry, _, body in verified_files(ROOT, json.loads(raw)):
        (bundle / entry["sha256"]).write_bytes(body)


def build_launcher(raw):
    with TemporaryDirectory(prefix="poker-launcher-") as tmp:
        directory = Path(tmp)
        stage_launcher(directory, raw)
        subprocess.run(
            ["go", "build", "-tags", "bundled", "-buildvcs=false", "-trimpath",
             "-ldflags=-s -w", "-o", EXE, "."],
            cwd=directory, check=True,
            env={**os.environ, "GOOS": "windows", "GOARCH": "amd64", "CGO_ENABLED": "0", "GOWORK": "off"},
        )
        return (directory / EXE).read_bytes()


def main():
    raw = (INTEGRITY / "login.json").read_bytes()
    manifest = json.loads(raw)
    login, = (entry for entry in manifest["entries"]
              if entry["path"] == "/" and entry["type"] == "html")
    build = manifest["build"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", build) or not re.fullmatch(r"[0-9a-f]{64}", login["sha256"]):
        raise ValueError("Invalid release identity")
    if manifest["version"] != 2 or "expires_at" in manifest:
        raise ValueError("Expected a version-checked manifest")
    binary = build_launcher(raw)
    if not binary.startswith(b"MZ") or b"poker-frontend-version-v1" not in binary or raw not in binary:
        raise ValueError("Invalid bundled Windows launcher")
    DIST.mkdir(exist_ok=True)
    goroot = subprocess.check_output(["go", "env", "GOROOT"], text=True).strip()
    readme_file = INTEGRITY / "README.md"
    content = readme_file.read_text(encoding="utf-8")
    before, after = content.split("<!-- build start -->")
    _, after = after.split("<!-- build end -->")
    header = f"""
- 构建号 `{build}`
- 清单生成于 `{manifest['issued_at']}`，没有固定到期日。每次启动时核对服务器签名的前端版本。
- 登录页 `GET /`，HTML 共 {login['size']} 字节，SHA-256 如下

```text
{login['sha256']}
```
"""
    readme = (before + "<!-- build start -->" + header + "<!-- build end -->" + after).encode()
    start = f'@echo off\r\ncd /d "%~dp0"\r\n"%~dp0{EXE}" -auto\r\npause\r\n'
    files = {
        EXE: binary,
        "Start.cmd": start.encode("ascii"),
        "ChangeSite.cmd": start.replace("-auto", "-auto -choose-site").encode("ascii"),
        "login.json": raw,
        "README.md": readme,
        "LICENSE-Go.txt": (Path(goroot) / "LICENSE").read_bytes(),
    }
    tmp = DIST / (ZIP + ".tmp")
    with ZipFile(tmp, "w") as archive:
        for name, data in files.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(tmp) as archive:
        for name, data in files.items():
            if archive.read(name) != data:
                raise ValueError(f"Archive verification failed for {name}")
    (DIST / EXE).write_bytes(binary)
    tmp.replace(DIST / ZIP)
    readme_file.write_bytes(readme)
    checks = (f"{sha256((DIST / ZIP).read_bytes())}  dist/{ZIP}\n"
              f"{sha256(raw)}  integrity/login.json\n"
              f"{sha256(binary)}  {EXE}\n")
    (INTEGRITY / "SHA256SUMS").write_bytes(checks.encode("ascii"))
    print(checks, end="")


if __name__ == "__main__":
    main()
