"""先核对数据库与恢复目录的持久身份，再重放或退款。见 docs/recovery-binding.md。"""
import asyncio
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.db.models import RecoveryBinding

_MARKER = ".database-uuid"
_LEGACY = re.compile(r"[0-9a-f]{64}")


def _sync(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _matches(path: Path, identity: bytes) -> bool:
    return (not path.is_symlink() and path.is_file() and path.stat().st_size == len(identity)
            and path.read_bytes() == identity)


def _publish_marker(directory: Path, identity: bytes) -> None:
    # 临时文件持久化后用硬链接原子发布，已有标记绝不覆盖。目录 fsync 在 DB 提交之前。
    marker = directory / _MARKER
    with NamedTemporaryFile(dir=directory, prefix=".binding-", delete_on_close=False) as tmp:
        tmp.write(identity)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        try:
            os.link(tmp.name, marker)
        except FileExistsError:
            if not _matches(marker, identity):
                raise RuntimeError("Recovery identity mismatch") from None


def _check_legacy(legacy: Path, root: Path, target: Path) -> None:
    # 旧 PG 目录名只绑定部分 URL 参数，不能据此判断文件归属。还要检查已变更 URL 的旧路径。
    for parent in {legacy.parent, root}:
        if not parent.exists():
            continue
        for path in parent.iterdir():
            if path == target or (path != legacy and not _LEGACY.fullmatch(path.name)):
                continue
            if path.is_symlink() or not path.is_dir():
                raise RuntimeError("Unsafe legacy recovery directory")
            journal = path / "journal"
            if (any((path / name).exists() for name in ("settlement.json", "deferred.json"))
                    or journal.is_symlink() or (journal.exists() and any(journal.glob("*.txn")))):
                raise RuntimeError("Unbound legacy recovery files. Review ownership before recovery or refund")


def _bind(root: Path, legacy: Path, database_uuid: str, bound: bool) -> Path:
    try:
        if str(UUID(database_uuid)) != database_uuid:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError("Invalid database recovery UUID") from None
    target = root / database_uuid
    marker = target / _MARKER
    identity = (database_uuid + "\n").encode("ascii")
    if not root.is_absolute() or root.is_symlink() or target.is_symlink():
        raise RuntimeError("Unsafe recovery directory")
    _check_legacy(legacy, root, target)
    if bound or marker.exists() or marker.is_symlink():
        # 包括标记已发布、首个绑定事务尚未 COMMIT 即停机的情况。
        if not _matches(marker, identity):
            raise RuntimeError("Bound recovery marker missing or mismatched. Restore the matching directory")
    else:
        # 升级前的恢复文件没有库 ID。人工核对后将其整体移入本库 UUID 目录并明确认领。
        if target.exists() and any(not item.name.startswith(".binding-") for item in target.iterdir()):
            if not _matches(target / ".adopt-legacy", identity):
                raise RuntimeError("Unmarked recovery files. Review ownership before adoption")
        target.mkdir(parents=True, mode=0o700, exist_ok=True)
        _publish_marker(target, identity)
    if not bound:
        # 即使前一进程在部分 fsync 后退出，也要把新建的各级目录项全部持久化。
        for directory in (target, *target.parents):
            _sync(directory)
    return target


async def bind_recovery_directory(sm: async_sessionmaker[AsyncSession], legacy: Path) -> Path:
    """生产调用。由迁移生成 UUID，首启只能确认绑定，不能擅自创建或替换库身份。"""
    root = Path(gameconfig.RECOVERY_ROOT) if gameconfig.RECOVERY_ROOT else legacy.parent
    async with sm.begin() as db:
        row = await db.scalar(select(RecoveryBinding).where(RecoveryBinding.id == 1).with_for_update())
        if row is None:
            raise RuntimeError("Missing database recovery identity. Check migration and restore before startup")
        task = asyncio.create_task(asyncio.to_thread(_bind, root, legacy, row.database_uuid, row.bound))
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise
        row.bound = True
    return result
