"""库身份与恢复路径必须在任何重放或退款之前核对。仅使用临时 SQLite。"""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app import gameconfig
from app.db import recovery_binding
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import RecoveryBinding
from app.db.recovery_binding import bind_recovery_directory


@pytest.fixture
async def deployment(tmp_path, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "development")
    monkeypatch.setattr(gameconfig.config, "RECOVERY_ROOT", "")
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/db.sqlite3")
    identity = str(uuid4())
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        async with sm.begin() as db:
            db.add(RecoveryBinding(database_uuid=identity, bound=False))
        yield sm, identity, tmp_path / "root" / ("a" * 64)
    finally:
        await engine.dispose()


async def test_first_binding_survives_dsn_change_and_deployment_move(deployment, tmp_path, monkeypatch):
    sm, identity, legacy = deployment
    monkeypatch.setattr(gameconfig.config, "RECOVERY_ROOT", str(tmp_path / "stable" / "recovery"))
    target = await bind_recovery_directory(sm, legacy)
    assert target == tmp_path / "stable" / "recovery" / identity
    marker = target / ".database-uuid"
    assert marker.read_text() == identity + "\n"
    assert not marker.stat().st_mode & 0o077
    assert not list(target.glob(".binding-*"))
    async with sm() as db:
        assert (await db.get(RecoveryBinding, 1)).bound
    pending = target / "journal" / "00000000000000000001.txn"
    pending.parent.mkdir()
    pending.write_bytes(b"pending")
    other_url = tmp_path / "new-release" / ("b" * 64)
    assert await bind_recovery_directory(sm, other_url) == target
    assert pending.read_bytes() == b"pending"


@pytest.mark.parametrize("failure", ["missing", "mismatch", "changed_root", "link"])
async def test_bound_marker_required_and_never_recreated(deployment, tmp_path, monkeypatch, failure):
    sm, identity, legacy = deployment
    target = await bind_recovery_directory(sm, legacy)
    assert target == legacy.parent / identity
    marker = target / ".database-uuid"
    if failure == "changed_root":
        monkeypatch.setattr(gameconfig.config, "RECOVERY_ROOT", str(tmp_path / "wrong"))
    elif failure == "mismatch":
        marker.write_text(str(uuid4()) + "\n")
    elif failure == "link":
        marker.rename(target / "other")
        marker.symlink_to(target / "other")
    else:
        marker.unlink()
    with pytest.raises(RuntimeError, match="marker"):
        await bind_recovery_directory(sm, legacy)
    assert not (tmp_path / "wrong").exists()
    if failure == "missing":
        assert not marker.exists()
    if failure == "mismatch":
        assert marker.read_text() != identity + "\n"


async def test_interrupted_directory_sync_can_retry_without_new_identity(deployment, monkeypatch):
    sm, identity, legacy = deployment
    with monkeypatch.context() as patch:
        def interrupted(_path):
            raise OSError("simulated power loss before database confirmation")
        patch.setattr(recovery_binding, "_sync", interrupted)
        with pytest.raises(OSError):
            await bind_recovery_directory(sm, legacy)
    async with sm() as db:
        assert not (await db.get(RecoveryBinding, 1)).bound
    marker = legacy.parent / identity / ".database-uuid"
    original = marker.stat().st_ino
    assert await bind_recovery_directory(sm, legacy) == marker.parent
    assert marker.stat().st_ino == original


@pytest.mark.parametrize("file", ["journal/00000000000000000001.txn", "settlement.json", "deferred.json"])
async def test_unbound_legacy_requires_manual_adoption_even_after_dsn_change(deployment, file):
    sm, identity, legacy = deployment
    original = legacy.with_name("b" * 64)
    pending = original / file
    pending.parent.mkdir(parents=True)
    pending.write_bytes(b"retain")
    with pytest.raises(RuntimeError, match="legacy"):
        await bind_recovery_directory(sm, legacy)
    assert pending.read_bytes() == b"retain"
    target = legacy.parent / identity
    original.rename(target)
    with pytest.raises(RuntimeError, match="Unmarked"):
        await bind_recovery_directory(sm, legacy)
    claim = target / ".adopt-legacy"
    claim.write_text(str(uuid4()) + "\n")
    with pytest.raises(RuntimeError, match="Unmarked"):
        await bind_recovery_directory(sm, legacy)
    claim.write_text(identity + "\n")
    assert await bind_recovery_directory(sm, legacy) == target
    assert (target / file).read_bytes() == b"retain"


async def test_missing_or_invalid_identity_stops_before_file_access(deployment):
    sm, _, legacy = deployment
    async with sm.begin() as db:
        row = await db.get(RecoveryBinding, 1)
        row.database_uuid = "../wrong"
    with pytest.raises(RuntimeError, match="Invalid database"):
        await bind_recovery_directory(sm, legacy)
    async with sm.begin() as db:
        await db.delete(await db.get(RecoveryBinding, 1))
    with pytest.raises(RuntimeError, match="Missing database"):
        await bind_recovery_directory(sm, legacy)
    assert not legacy.parent.exists()


@pytest.mark.parametrize("value", ["relative", "/tmp/../other", "/bad\x00name"])
def test_root_must_be_absolute_or_empty(value):
    with pytest.raises(ValidationError, match="RECOVERY_ROOT"):
        gameconfig.GameConfig(_env_file=gameconfig._ENV_DIR / "poker.env.example", RECOVERY_ROOT=value)
