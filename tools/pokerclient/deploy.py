"""Prepare a new desktop trial release only. Does not switch current, change env or restart services."""

import argparse
from base64 import b64decode
import grp
import gzip
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from catalog import NATIVE, object_id

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TRIAL = Path("/opt/poker-trial")
LIVE = HERE / "out/live"
EDGE = HERE / "edge.conf"
MAX_MANIFEST = 2 << 20


def check_edge(nginx, config):
    # nginx -t can create a PID file and temp directories. Never touch the running edge.
    with TemporaryDirectory(prefix="poker-edge-check-", dir="/tmp") as scratch:
        test = Path(scratch) / "edge.conf"
        test.write_text(config.read_text().replace("/run/poker-trial-edge/", scratch + "/"))
        subprocess.run([nginx, "-t", "-q", "-e", "stderr", "-c", test], check=True)


def regular(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            path.resolve(strict=True) != path or not 0 < info.st_size <= limit):
        raise ValueError(f"Invalid staging file: {path.name}")
    return path


def install(source, dest, mode, gid=0):
    shutil.copyfile(source, dest)
    os.chown(dest, 0, gid)
    dest.chmod(mode)


def release_inputs(raw, live=LIVE, native_raw=None):
    """Check the publish output against this exact UI. Do not log private metadata."""
    manifest = json.loads(raw)
    build = manifest["build"]
    entries = manifest["entries"]
    if (manifest["version"] != 2 or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._+-]{0,127}", build)
            or len(entries) > 4096 or sum(e["path"] == "/" and e["type"] == "html" for e in entries) != 1):
        raise ValueError("Invalid desktop manifest")
    metadata = regular(live / "metadata.json", 4 << 20)
    envelope = json.loads(metadata.read_bytes())
    descriptor = json.loads(b64decode(envelope["signed"], validate=True))
    seq = descriptor["seq"]
    if (type(seq) is not int or not 1 <= seq < 2**64 or seq != envelope["seq"]
            or descriptor["target"] != "windows-amd64" or not envelope.get("signature")
            or not envelope.get("key")):
        raise ValueError("Invalid release descriptor")
    compressed = b64decode(descriptor["manifest_gzip"], validate=True)
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        if stream.read(MAX_MANIFEST + 1) != raw:
            raise ValueError("Published update and desktop bundle differ")
    objects = {e["sha256"] for e in entries}
    objects.add(descriptor["exe"]["sha256"])
    if any(not re.fullmatch("[0-9a-f]{64}", digest) for digest in objects):
        raise ValueError("Invalid object ID")
    source = live / "public" / str(seq)
    expected = {digest + ".bin" for digest in objects}
    if "platforms" in envelope:
        if set(envelope["platforms"]) != set(NATIVE):
            raise ValueError("Incomplete platform catalog")
        ui = native_raw or raw
        for target, extra in envelope["platforms"].items():
            d = json.loads(b64decode(extra["signed"], validate=True))
            if (extra["seq"] != seq or d["seq"] != seq or d["target"] != target
                    or not extra.get("signature") or not extra.get("key")):
                raise ValueError("Wrong platform release")
            with gzip.GzipFile(fileobj=io.BytesIO(b64decode(d["manifest_gzip"], validate=True))) as stream:
                if stream.read(MAX_MANIFEST + 1) != ui:
                    raise ValueError("Native UI differs from local build")
            hashes = {e["sha256"] for e in json.loads(ui)["entries"]} | {d["exe"]["sha256"]}
            if any(not re.fullmatch("[0-9a-f]{64}", digest) for digest in hashes):
                raise ValueError("Invalid platform object")
            expected.update(object_id(target, digest) + ".bin" for digest in hashes)
    if (source.resolve(strict=True) != source or set(source.parent.iterdir()) != {source}
            or {p.name for p in source.iterdir()} != expected):
        raise ValueError("Unexpected or missing public release files")
    return build, metadata, source, sorted(expected)


def add_platforms():
    """One-time extension of a Windows-only sequence. No backend or symlink switch."""
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo after the local catalog preflight.")
    current = (TRIAL / "current").resolve(strict=True)
    if current.parent != TRIAL / "releases":
        raise ValueError("Unexpected release location")
    raw = regular(current / "login.json", MAX_MANIFEST).read_bytes()
    native = regular(HERE / "bundle/login.json", MAX_MANIFEST).read_bytes()
    _, metadata, source, expected = release_inputs(raw, HERE / "out/catalog", native)
    private = regular(current / "service/metadata.json", 4 << 20)
    original = private.read_bytes()
    published = metadata.read_bytes()
    base = json.loads(published)
    if set(base.pop("platforms")) != set(NATIVE) or base != json.loads(original):
        raise ValueError("Cannot modify a previously issued release")
    dest = current / "www/client/releases" / source.name
    if dest.resolve(strict=True) != dest:
        raise ValueError("Unexpected public path")
    gid = grp.getgrnam("poker_trial").gr_gid
    with TemporaryDirectory(dir=private.parent) as folder:
        tmp = Path(folder)
        for filename in expected:
            src = regular(source / filename, 130 << 20)
            dst = dest / filename
            if os.path.lexists(dst):
                if regular(dst, 130 << 20).read_bytes() != src.read_bytes():
                    raise ValueError("Object overwrite refused")
                continue
            install(src, tmp / filename, 0o644)
            os.link(tmp / filename, dst)
            (tmp / filename).unlink()
        if private.read_bytes() != original or (TRIAL / "current").resolve() != current:
            raise ValueError("Live release changed during staging")
        temporary = tmp / "metadata.json"
        temporary.write_bytes(published)
        os.chown(temporary, 0, gid)
        temporary.chmod(0o640)
        temporary.replace(private)
    print("Added signed platform releases", source.name, "total objects", len(expected))


def keep_previous_downloads(current, public_root, new_seq):
    """An in-flight bootstrap can still point at the previous encrypted objects."""
    private = current / "service/metadata.json"
    if not os.path.lexists(private):
        return  # first desktop release
    seq = json.loads(regular(private, 4 << 20).read_bytes())["seq"]
    if type(seq) is not int or not 0 < seq < new_seq:
        raise ValueError("Expected a newer desktop release")
    source = current / "www/client/releases" / str(seq)
    if source.resolve(strict=True) != source:
        raise ValueError("Unexpected previous public directory")
    target = public_root / str(seq)
    target.mkdir()
    target.chmod(0o755)
    for obj in source.iterdir():
        if not re.fullmatch(r"[0-9a-f]{64}\.bin", obj.name):
            raise ValueError("Unexpected previous public object")
        install(regular(obj, 130 << 20), target / obj.name, 0o644)


def stage():
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo to stage a release, or use --check-edge without sudo.")
    # Reuse the trial's backend-only copy rules and relocatable service venv.
    sys.path.insert(0, str(REPO / ".agents/skills/poker-trial-deploy/scripts"))
    from stage_trial_release import stage_service

    current = (TRIAL / "current").resolve(strict=True)
    releases = TRIAL / "releases"
    if current.parent != releases or releases.is_symlink():
        raise ValueError("Unexpected active release directory")
    raw = regular(HERE / "bundle/login.json", MAX_MANIFEST).read_bytes()
    catalog = HERE / "out/catalog"
    previous = current / "service/metadata.json"
    active = json.loads(regular(previous, 4 << 20).read_bytes()) if previous.exists() else {}
    source_root = catalog if (catalog / "metadata.json").is_file() else LIVE
    build, metadata, source, objects = release_inputs(raw, source_root)
    if "platforms" in active and "platforms" not in json.loads(metadata.read_bytes()):
        raise ValueError("Cannot drop other platforms from an active catalog")
    target = releases / build
    if os.path.lexists(target):
        raise FileExistsError(target)
    helper = regular(HERE / "out/boothelper", 64 << 20)
    gid = grp.getgrnam("poker_trial").gr_gid
    with TemporaryDirectory(prefix=".staging-" + build + "-", dir=releases) as scratch:
        staging = Path(scratch)
        service = staging / "service"
        stage_service(REPO, current, service, reuse_service=False)
        install(helper, service / "boothelper", 0o750, gid)
        install(metadata, service / "metadata.json", 0o640, gid)
        (staging / "login.json").write_bytes(raw)
        (staging / "login.json").chmod(0o644)
        install(current / "nginx", staging / "nginx", 0o755)
        install(EDGE, staging / "edge.conf", 0o644)

        # The DynamicUser edge can traverse only this public tree. Never copy live/ wholesale.
        root = staging
        for name in ("www", "client", "releases", source.name):
            root /= name
            root.mkdir()
            root.chmod(0o755)
        for filename in objects:
            install(regular(source / filename, 130 << 20), root / filename, 0o644)
        keep_previous_downloads(current, root.parent, int(source.name))
        check_edge(staging / "nginx", staging / "edge.conf")
        staging.chmod(0o755)
        # -T prevents nesting and -n refuses an existing release, including an empty directory.
        subprocess.run(["mv", "-nT", staging, target], check=True)
        if staging.exists():
            raise FileExistsError(target)
    print(json.dumps({"release_id": build, "release_path": str(target),
                      "sequence": source.name, "objects": len(objects)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-edge", action="store_true", help="Only validate nginx syntax in a temporary directory")
    parser.add_argument("--add-platforms", action="store_true", help="Extend current Windows release only")
    args = parser.parse_args()
    if args.check_edge:
        check_edge(TRIAL / "current/nginx", EDGE)
        print("nginx -t OK")
    elif args.add_platforms:
        add_platforms()
    else:
        stage()
