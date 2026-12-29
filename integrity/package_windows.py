"""Package the local trusted build. No network, signing or repository writes outside release files."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
INTEGRITY = ROOT / "integrity"
EXE = "PokerVerify-windows-amd64.exe"
ZIP = "PokerVerify-windows-amd64.zip"
MANIFEST_URL = b"https://api.github.com/repos/mogutusi/poker_platform/contents/integrity/login.json?ref=develop"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    raw = (INTEGRITY / "login.json").read_bytes()
    manifest = json.loads(raw)
    login, = (entry for entry in manifest["entries"]
              if entry["path"] == "/" and entry["type"] == "html")
    build = manifest["build"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", build) or not re.fullmatch(r"[0-9a-f]{64}", login["sha256"]):
        raise ValueError("Invalid release identity")
    binary = (DIST / EXE).read_bytes()
    page = (ROOT / "frontend/.next/server/app/index.html").read_bytes()
    if (len(page), sha256(page)) != (login["size"], login["sha256"]):
        raise ValueError("Rebuild the manifest from the exact release directory first")
    if not binary.startswith(b"MZ"):
        raise ValueError("Build the Windows binary first")
    if MANIFEST_URL not in binary:
        raise ValueError("Rebuild the Windows launcher with the develop manifest URL before packaging")
    goroot = subprocess.check_output(["go", "env", "GOROOT"], text=True).strip()
    readme_file = INTEGRITY / "README.md"
    content = readme_file.read_text(encoding="utf-8")
    before, after = content.split("<!-- build start -->")
    _, after = after.split("<!-- build end -->")
    header = f"""
- 构建号 `{build}`
- 有效期从 `{manifest['issued_at']}` 到 `{manifest['expires_at']}`，时间均为 UTC
- 登录页 `GET /`，HTML 共 {login['size']} 字节，SHA-256 如下

```text
{login['sha256']}
```
"""
    readme = (before + "<!-- build start -->" + header + "<!-- build end -->" + after).encode()
    start = f'@echo off\r\ncd /d "%~dp0"\r\n"%~dp0{EXE}" -auto -manifest "%~dp0login.json"\r\npause\r\n'
    files = {
        EXE: binary,
        "Start.cmd": start.encode("ascii"),
        "ChangeSite.cmd": start.replace("-auto ", "-auto -choose-site ").encode("ascii"),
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
    tmp.replace(DIST / ZIP)
    readme_file.write_bytes(readme)
    checks = (f"{sha256((DIST / ZIP).read_bytes())}  dist/{ZIP}\n"
              f"{sha256(raw)}  integrity/login.json\n"
              f"{sha256(binary)}  {EXE}\n")
    (INTEGRITY / "SHA256SUMS").write_bytes(checks.encode("ascii"))
    print(checks, end="")


if __name__ == "__main__":
    main()
