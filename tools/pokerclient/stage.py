"""Build the desktop-only Next target without touching the deployed browser build."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from service.deploy.export_verified import verified_files


def stage():
    source = ROOT / "frontend"
    with tempfile.TemporaryDirectory(prefix="poker-desktop-") as tmp:
        root = Path(tmp)
        web = root / "frontend"
        web.mkdir()
        for name in ("src", "public", "scripts"):
            shutil.copytree(source / name, web / name)
        for name in ("package.json", "package-lock.json", "tsconfig.json", "next-env.d.ts",
                     "next.config.js", "postcss.config.js", ".eslintrc.json"):
            shutil.copyfile(source / name, web / name)
        (web / "node_modules").symlink_to(source / "node_modules", target_is_directory=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("NEXT_PUBLIC_")}
        env.update(NEXT_PUBLIC_POKER_DESKTOP="1", NEXT_TELEMETRY_DISABLED="1")
        subprocess.run(["npm", "run", "build"], cwd=web, env=env, check=True)
        subprocess.run(["node", "scripts/generate-integrity.mjs"], cwd=web, env=env, check=True)
        raw = (root / "integrity/login.json").read_bytes()
        manifest = json.loads(raw)
        files = {entry["sha256"]: body for entry, _, body in verified_files(root, manifest)}
        home = files[manifest["entries"][0]["sha256"]]
        if b'id="kuser"' in home or not any(b"main.Client.Login" in body for body in files.values()):
            raise ValueError("desktop login was not built")
        dest = HERE / "bundle"
        dest.mkdir(exist_ok=True)
        for digest, body in files.items():
            (dest / digest).write_bytes(body)
        (dest / "login.json").write_bytes(raw)
        for path in dest.iterdir():
            if re.fullmatch("[0-9a-f]{64}", path.name) and path.name not in files:
                path.unlink()
        print("Verified desktop build", manifest["build"], len(files), "objects")


if __name__ == "__main__":
    stage()
