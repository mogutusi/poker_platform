import os
from pathlib import Path

import pytest

from deploy.prune_releases import active_releases, execute_prune, plan_prune


def _make_release(releases: Path, name: str, mtime: float) -> Path:
    d = releases / name
    d.mkdir(parents=True)
    (d / "marker.txt").write_text(name)
    os.utime(d, (mtime, mtime))
    return d


def test_keeps_only_current_and_previous_release(tmp_path: Path):
    releases = tmp_path / "releases"
    _make_release(releases, "r1", 1000.0)
    _make_release(releases, "r2", 2000.0)
    _make_release(releases, "r3", 3000.0)
    r4 = _make_release(releases, "r4", 4000.0)
    (tmp_path / "current").symlink_to(r4)

    dry = execute_prune(tmp_path, keep=2, dry_run=True, now=4100.0, in_use=set())
    assert dry.current == "r4"
    assert dry.kept == ("r3", "r4")
    assert dry.pruned == ("r1", "r2")
    assert (releases / "r1").exists() and (releases / "r2").exists()

    done = execute_prune(tmp_path, keep=2, dry_run=False, now=4100.0, in_use=set())
    assert done.kept == ("r3", "r4")
    assert done.pruned == ("r1", "r2")
    assert sorted(p.name for p in releases.iterdir()) == ["r3", "r4"]


def test_protects_newer_staging_release_without_evicting_previous(tmp_path: Path):
    releases = tmp_path / "releases"
    _make_release(releases, "r1", 1000.0)
    _make_release(releases, "r2", 2000.0)
    r3 = _make_release(releases, "r3", 3000.0)
    _make_release(releases, "r4_staging", 3500.0)
    (tmp_path / "current").symlink_to(r3)

    # Within staging grace window: r4_staging is protected AND r2 stays as fallback
    plan = execute_prune(tmp_path, keep=2, staging_grace_seconds=3600.0, now=3600.0, in_use=set())
    assert plan.kept == ("r2", "r3")
    assert plan.staging == ("r4_staging",)
    assert plan.pruned == ("r1",)
    assert sorted(p.name for p in releases.iterdir()) == ["r2", "r3", "r4_staging"]

    # Once staging grace expires (e.g. abandoned build or rolled-back crash >1h ago), r4_staging is pruned
    expired = execute_prune(tmp_path, keep=2, staging_grace_seconds=3600.0, now=8000.0, in_use=set())
    assert expired.kept == ("r2", "r3")
    assert expired.pruned == ("r4_staging",)
    assert sorted(p.name for p in releases.iterdir()) == ["r2", "r3"]


def test_protects_in_use_release_and_detects_proc_links(tmp_path: Path):
    releases = tmp_path / "releases"
    r1 = _make_release(releases, "r1", 1000.0)
    _make_release(releases, "r2", 2000.0)
    r3 = _make_release(releases, "r3", 3000.0)
    (tmp_path / "current").symlink_to(r3)

    fake_proc = tmp_path / "proc"
    pid_dir = fake_proc / "12345"
    (pid_dir / "fd").mkdir(parents=True)
    (pid_dir / "cwd").symlink_to(r1 / "service")
    used = active_releases(releases, proc_root=fake_proc)
    assert used == {r1.resolve()}

    plan = execute_prune(tmp_path, keep=2, now=3100.0, in_use=used)
    assert plan.kept == ("r2", "r3")
    assert plan.in_use == ("r1",)
    assert plan.pruned == ()
    assert (releases / "r1").exists()


def test_refuses_invalid_keep_or_broken_current_symlink(tmp_path: Path):
    releases = tmp_path / "releases"
    r1 = _make_release(releases, "r1", 1000.0)
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(ValueError, match="at least 2"):
        plan_prune(tmp_path, keep=1)

    with pytest.raises(RuntimeError, match="symlink"):
        plan_prune(tmp_path, keep=2)

    (tmp_path / "current").symlink_to(outside)
    with pytest.raises(RuntimeError, match="outside"):
        plan_prune(tmp_path, keep=2)

    (tmp_path / "current").unlink()
    (tmp_path / "current").symlink_to(releases / "missing")
    with pytest.raises(FileNotFoundError):
        plan_prune(tmp_path, keep=2)

    assert r1.exists()


def test_ignores_symlinks_inside_releases_dir(tmp_path: Path):
    releases = tmp_path / "releases"
    _make_release(releases, "r1", 1000.0)
    _make_release(releases, "r2", 2000.0)
    r3 = _make_release(releases, "r3", 3000.0)
    outside = tmp_path / "do_not_touch"
    outside.mkdir()
    (outside / "important").write_text("keep")
    (releases / "stray_link").symlink_to(outside)
    (tmp_path / "current").symlink_to(r3)

    execute_prune(tmp_path, keep=2, now=3100.0, in_use=set())
    assert (outside / "important").read_text() == "keep"
    assert not (releases / "r1").exists()
