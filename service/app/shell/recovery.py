"""写入失败时的本地恢复文件。一个数据库一个目录，每类写入至多一份未完成的批次。"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import TypeAdapter
from sqlalchemy.engine import URL

from app.core.events import PersistPayload
from app.core.records import ChipGrantWrite, HandRecordWrite, PointsWrite, ShownCardsWrite
from app.db.dm_records import DMReadCursorWrite, DMWrite
from app.db.ledger import Settlement

_SETTLEMENT = TypeAdapter(Settlement)
_TYPES = {cls.__name__: TypeAdapter(cls) for cls in (
    PointsWrite, HandRecordWrite, ChipGrantWrite, ShownCardsWrite, DMWrite, DMReadCursorWrite,
)}


def recovery_directory(url: URL) -> Path | None:
    # 内存数据库只用于测试。文件库按绝对路径隔离，PG 用公开的库标识，文件名不含凭证。
    if url.get_backend_name() == "sqlite":
        if not url.database or url.database == ":memory:":
            return None
        path = Path(url.database).resolve()
        return path.parent / ".poker-recovery" / path.name
    identity = json.dumps([url.get_backend_name(), url.host, url.port, url.database])
    return Path(__file__).resolve().parents[2] / ".poker-recovery" / hashlib.sha256(identity.encode()).hexdigest()


def _sync_directory(directory: Path) -> None:
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _store(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 只接受带版本号的类型白名单 JSON。临时文件 0600，写完和 fsync 后再原子换名。
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as tmp:
        json.dump({"version": 1, **value}, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        os.replace(tmp.name, path)
    _sync_directory(path.parent)


class RecoveryFile:
    def __init__(self, directory: Path | None, name: str):
        self.path = directory / name if directory else None
        self.pending = bool(self.path and self.path.exists())

    async def save(self, payload: Settlement | list[PersistPayload]) -> None:
        if self.path is None:
            return

        def write():
            if isinstance(payload, Settlement):
                data = {"settlement": _SETTLEMENT.dump_python(payload, mode="json")}
            else:
                data = {"events": [
                    [type(p).__name__, _TYPES[type(p).__name__].dump_python(p, mode="json")] for p in payload
                ]}
            _store(self.path, data)

        # cancellation 不能让慢写覆盖关闭阶段较新的快照。
        task = asyncio.create_task(asyncio.to_thread(write))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as cancelled:
            try:
                await task
            except Exception as error:
                raise cancelled from error
            self.pending = True
            raise
        self.pending = True

    def read(self) -> Settlement | list[PersistPayload]:
        if self.path is None:
            raise RuntimeError("recovery file unavailable")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data["version"] != 1:
            raise ValueError("unknown recovery file version")
        if "settlement" in data:
            return _SETTLEMENT.validate_python(data["settlement"])
        return [_TYPES[tag].validate_python(record) for tag, record in data["events"]]

    async def clear(self) -> None:
        if self.pending and self.path is not None:
            await asyncio.to_thread(self.path.unlink, missing_ok=True)
            await asyncio.to_thread(_sync_directory, self.path.parent)
            self.pending = False
