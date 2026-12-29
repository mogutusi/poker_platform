"""Export only the files in the published launcher manifest, without a public Node process."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import time
from datetime import datetime


def verified_files(root: Path, manifest: dict):
    """Yield only verified public files, shared by Nginx and the Windows launcher."""
    frontend = root / "frontend"
    build = frontend / ".next"
    if (build / "BUILD_ID").read_text().strip() != manifest["build"]:
        raise ValueError("build differs from published manifest")
    issued, expires = [datetime.fromisoformat(manifest[key]).timestamp() for key in ("issued_at", "expires_at")]
    if not issued <= time.time() < expires:
        raise ValueError("verification window is not active")
    for entry in manifest["entries"]:
        route, kind = entry["path"], entry["type"]
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]*", route) or "//" in route or ".." in route:
            raise ValueError(route)
        relative = route[1:]
        if kind in ("html", "rsc"):
            leaf = (relative or "index") + "." + kind
            src = build / "server/app" / leaf
            dst = Path("pages") / leaf
        elif kind == "asset" and route.startswith("/_next/static/"):
            src = build / route.removeprefix("/_next/")
            dst = Path(relative)
        elif kind == "asset" and route.startswith(("/cards/", "/memes/", "/sounds/")):
            src = frontend / "public" / relative
            dst = Path(relative)
        else:
            raise ValueError(route)
        body = src.read_bytes()
        if len(body) != entry["size"] or hashlib.sha256(body).hexdigest() != entry["sha256"]:
            raise ValueError(f"asset differs from published manifest: {route}")
        yield entry, dst, body


def export(root: Path, target: Path) -> None:
    manifest = json.loads((root / "integrity/login.json").read_text())
    target.mkdir()
    for _, relative, body in verified_files(root, manifest):
        dst = target / relative
        dst.parent.mkdir(exist_ok=True, parents=True)
        with dst.open("xb") as out:
            out.write(body)
        # 浏览器按 Accept-Encoding 协商。启动器请求 identity，核验的仍是清单原文。
        if dst.suffix in {".js", ".css", ".html", ".rsc"}:
            with dst.with_suffix(dst.suffix + ".gz").open("xb") as out:
                out.write(gzip.compress(body, compresslevel=6, mtime=0))
    print("Verified and exported", len(manifest["entries"]), "entries for", manifest["build"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="fresh staging directory")
    export(Path(__file__).resolve().parents[2], parser.parse_args().target)
