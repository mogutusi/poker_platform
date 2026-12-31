"""Build one private bootstrap catalog from independent, signed platform releases."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
NATIVE = ("darwin-arm64", "darwin-amd64", "android-arm64")


def object_id(target, digest):
    return sha256((target + "\0" + digest).encode("ascii")).hexdigest()


def build(args):
    windows = args.windows.resolve(strict=True)
    destination = args.output.resolve()
    if destination.exists():
        raise FileExistsError(destination)
    base = json.loads((windows / "metadata.json").read_bytes())
    if set(base) != {"seq", "key", "signed", "signature"}:
        raise ValueError("Expected a Windows publish directory")
    seq = str(base["seq"])
    base["platforms"] = {}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        root = Path(temp)
        publish = root / "publish"
        subprocess.run(["go", "build", "-trimpath", "-o", publish, "./cmd/publish"], cwd=HERE, check=True)
        merged = root / "catalog"
        merged.mkdir(mode=0o700)
        shutil.copytree(windows / "public", merged / "public")
        for target in NATIVE:
            stage = root / target
            exe = HERE / "out" / ("PokerVerify-" + target + (".apk" if target == "android-arm64" else ""))
            subprocess.run([publish, "-target", target, "-key", args.key.resolve(strict=True), "-seq", seq,
                            "-exe-version", str(args.android_version if target.startswith("android") else args.mac_version),
                            "-exe", exe, "-out", stage], cwd=HERE, check=True)
            base["platforms"][target] = json.loads((stage / "metadata.json").read_bytes())
            for src in (stage / "public" / seq).iterdir():
                dst = merged / "public" / seq / src.name
                if dst.exists():
                    raise ValueError("Duplicate object name")
                src.rename(dst)
        raw = json.dumps(base, separators=(",", ":")).encode("ascii")
        if len(raw) > (4 << 20) - 1024:
            raise ValueError("Catalog too large for the bootstrap envelope")
        metadata = merged / "metadata.json"
        metadata.write_bytes(raw)
        metadata.chmod(0o600)
        merged.rename(destination)
    print("Private catalog created", destination, "sequence", seq, "bytes", len(raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mac-version", type=int, required=True)
    parser.add_argument("--android-version", type=int, required=True)
    build(parser.parse_args())
