"""Prune old release directories under /opt/poker-trial, keeping current and previous."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import time


@dataclass(frozen=True)
class PrunePlan:
    current: str
    kept: tuple[str, ...]
    staging: tuple[str, ...]
    in_use: tuple[str, ...]
    pruned: tuple[str, ...]


def active_releases(releases_dir: Path, proc_root: Path = Path("/proc")) -> set[Path]:
    """Return resolved release directories currently referenced by live processes."""
    resolved_base = releases_dir.resolve(strict=True)
    used: set[Path] = set()
    if not proc_root.is_dir():
        return used
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        candidates = [entry / "cwd", entry / "exe"]
        fd_dir = entry / "fd"
        try:
            if fd_dir.is_dir():
                candidates.extend(fd_dir.iterdir())
        except OSError:
            pass
        for link in candidates:
            try:
                target = Path(os.readlink(link))
                if not target.is_absolute():
                    continue
                resolved = target.resolve(strict=False)
            except OSError:
                continue
            if resolved.parent == resolved_base:
                used.add(resolved)
            elif resolved_base in resolved.parents:
                rel = resolved.relative_to(resolved_base).parts[0]
                used.add(resolved_base / rel)
    return used


def plan_prune(
    root: Path,
    *,
    keep: int = 2,
    staging_grace_seconds: float = 3600.0,
    now: float | None = None,
    in_use: set[Path] | None = None,
) -> PrunePlan:
    if keep < 2:
        raise ValueError("keep must be at least 2 (current + previous)")
    current_link = root / "current"
    if not current_link.is_symlink():
        raise RuntimeError(f"{current_link} must be a symlink to the active release")
    releases_dir = (root / "releases").resolve(strict=True)
    current_dir = current_link.resolve(strict=True)
    if not current_dir.is_dir() or current_dir.parent != releases_dir:
        raise RuntimeError(f"{current_link} target {current_dir} is outside {releases_dir}")

    now_ts = time.time() if now is None else now
    active = active_releases(releases_dir) if in_use is None else {p.resolve(strict=False) for p in in_use}

    entries: list[tuple[int, str, Path]] = []
    for child in releases_dir.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        st = child.lstat()
        entries.append((st.st_mtime_ns, child.name, child))

    current_mtime_ns = current_dir.lstat().st_mtime_ns
    grace_ns = int(max(0.0, staging_grace_seconds) * 1_000_000_000)

    kept_dirs: set[Path] = {current_dir}
    staging_dirs: set[Path] = set()
    older_or_equal: list[tuple[int, str, Path]] = []
    newer_expired: list[tuple[int, str, Path]] = []

    for mtime_ns, name, path in entries:
        if path == current_dir:
            continue
        if mtime_ns > current_mtime_ns and (now_ts * 1_000_000_000 - mtime_ns) < grace_ns:
            staging_dirs.add(path)
        elif mtime_ns <= current_mtime_ns:
            older_or_equal.append((mtime_ns, name, path))
        else:
            newer_expired.append((mtime_ns, name, path))

    older_or_equal.sort(reverse=True)
    newer_expired.sort(reverse=True)
    fallback_slots = keep - 1
    for _, _, path in (*older_or_equal, *newer_expired):
        if len(kept_dirs) - 1 >= fallback_slots:
            break
        kept_dirs.add(path)

    protected = kept_dirs | staging_dirs | active
    pruned_dirs = sorted(
        (path for _, _, path in entries if path not in protected),
        key=lambda p: (p.lstat().st_mtime_ns, p.name),
    )

    return PrunePlan(
        current=current_dir.name,
        kept=tuple(sorted(p.name for p in kept_dirs)),
        staging=tuple(sorted(p.name for p in staging_dirs)),
        in_use=tuple(sorted(p.name for p in active if p.parent == releases_dir)),
        pruned=tuple(p.name for p in pruned_dirs),
    )


def execute_prune(
    root: Path,
    *,
    keep: int = 2,
    staging_grace_seconds: float = 3600.0,
    dry_run: bool = False,
    now: float | None = None,
    in_use: set[Path] | None = None,
) -> PrunePlan:
    plan = plan_prune(
        root,
        keep=keep,
        staging_grace_seconds=staging_grace_seconds,
        now=now,
        in_use=in_use,
    )
    if not dry_run:
        releases_dir = (root / "releases").resolve(strict=True)
        current_dir = (root / "current").resolve(strict=True)
        for name in plan.pruned:
            target = releases_dir / name
            if target == current_dir or target.parent != releases_dir or target.is_symlink():
                raise RuntimeError(f"Refusing to remove unsafe release target: {target}")
            shutil.rmtree(target)
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/opt/poker-trial"), help="deployment root directory")
    parser.add_argument("--keep", type=int, default=2, help="number of releases to keep (>=2)")
    parser.add_argument(
        "--staging-grace-seconds",
        type=float,
        default=3600.0,
        help="protect directories newer than current for this many seconds during staging",
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would be pruned without deleting")
    args = parser.parse_args()
    plan = execute_prune(
        args.root,
        keep=args.keep,
        staging_grace_seconds=args.staging_grace_seconds,
        dry_run=args.dry_run,
    )
    print(
        json.dumps(
            {
                "dry_run": args.dry_run,
                "current": plan.current,
                "kept": list(plan.kept),
                "staging": list(plan.staging),
                "in_use": list(plan.in_use),
                "pruned": list(plan.pruned),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
