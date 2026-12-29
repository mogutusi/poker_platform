"""单进程、单生产者的有界顺序结算日志。只在本地文件持久化后发布 World。"""
import asyncio
import json
import logging
import os
import time
import zlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from app import gameconfig
from app.db.ledger import Ledger, Settlement
from app.shell.recovery import _SETTLEMENT, _sync_directory

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BalanceView:
    nickname: str
    points: int
    table: int


@dataclass
class _Pending:
    batch: Settlement
    path: Path | None
    size: int
    done: asyncio.Event
    grant_result: asyncio.Future[bool | None] | None = None


def _prepare(directory: Path) -> list[Path]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 第一次建目录时也需要父目录落盘。临时文件从未发布到内存。
    for path in (directory.parent.parent, directory.parent, directory):
        _sync_directory(path.parent)
    (directory / ".writing").unlink(missing_ok=True)
    paths = sorted(directory.glob("*.txn"))
    last = None
    for path in paths:
        seq = int(path.stem)
        if path.name != f"{seq:020d}.txn" or (last is not None and seq != last + 1):
            raise ValueError("unexpected settlement journal sequence")
        last = seq
    return paths


def _publish(path: Path, data: bytes) -> None:
    tmp = path.parent / ".writing"
    if path.exists():
        # rename 已经成功、目录同步失败时，重试同一条记录，不覆盖其他内容。
        if path.read_bytes() != data:
            raise RuntimeError("settlement journal collision")
    else:
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    _sync_directory(path.parent)


def _remove(path: Path) -> None:
    path.unlink(missing_ok=True)
    _sync_directory(path.parent)


def _decode(path: Path) -> Settlement:
    record = json.loads(path.read_bytes())
    raw = record["payload"].encode()
    if record["version"] != 1 or record["seq"] != int(path.stem) or zlib.crc32(raw) != record["crc32"]:
        raise ValueError("damaged settlement journal")
    batch = _SETTLEMENT.validate_json(raw)
    if batch.grant is not None:
        raise ValueError("unexpected grant in settlement journal")
    return batch


async def _disk(function, *args):
    # 关闭期间必须等后台文件操作完成，不能让旧线程在新实例接手后继续改文件。
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class JournalLimitError(RuntimeError):
    """单条记录无法容纳，停机并核查配置，不能无限等待。"""


class SettlementJournal:
    def __init__(self, directory: Path, ledger: Ledger):
        self.directory = directory / "journal"
        self.ledger = ledger
        self.seq = 0
        self.pending: deque[_Pending] = deque()
        self.views: dict[int, BalanceView] = {}
        self._latest: dict[int, _Pending] = {}
        self._grants: set[int] = set()
        self._wake = asyncio.Event()
        self.bytes = 0
        self._recent: deque[float] = deque()
        self._blocked = False
        self._warned = False
        self.failed_at: float | None = None
        self.failures = 0
        self.stats_dirty: asyncio.Event | None = None

    def _prune(self) -> None:
        now = time.monotonic()
        while self._recent and self._recent[0] <= now - 60:
            self._recent.popleft()

    def status(self) -> dict:
        self._prune()
        percent = 100 * max(len(self.pending) / gameconfig.JOURNAL_MAX_RECORDS,
                            self.bytes / gameconfig.JOURNAL_MAX_BYTES,
                            len(self._recent) / gameconfig.JOURNAL_MAX_PER_MINUTE)
        return dict(records=len(self.pending), bytes=self.bytes, writes_last_minute=len(self._recent),
                    warning=percent >= gameconfig.JOURNAL_ALERT_PERCENT or self._blocked or bool(self.failures),
                    stalled=self._blocked or self.failed_at is not None, failures=self.failures)

    def _alarm(self):
        status = self.status()
        if status["warning"] and not self._warned:
            log.warning("settlement journal warning %s", status)
        self._warned = status["warning"]

    async def recover(self) -> None:
        for path in await _disk(_prepare, self.directory):
            try:
                batch = await _disk(_decode, path)
            except Exception:
                raise RuntimeError("Unreadable settlement journal. Stop and review before refunding") from None
            if not await self.ledger.commit(batch):
                raise RuntimeError("cannot recover settlement")
            await _disk(_remove, path)

    async def barrier(self) -> None:
        # 只等调用时已发布的最后一条，后续批次不延长等待。
        if self.pending:
            await self.pending[-1].done.wait()

    async def grant(self, batch: Settlement) -> bool | None:
        # 发放本身已经以 issuing 状态在 PostgreSQL 持久化。满时由补偿轮询重新投递。
        if (batch.request_id in self._grants or len(self.pending) >= gameconfig.JOURNAL_MAX_RECORDS
                or self._blocked or self.failed_at is not None):
            return False
        assert batch.request_id is not None and batch.grant is not None
        self._grants.add(batch.request_id)
        result = asyncio.get_running_loop().create_future()
        self.pending.append(_Pending(batch, None, 0, asyncio.Event(), result))
        self._wake.set()
        return await result

    async def append(self, batch: Settlement, names: dict[int, str]) -> None:
        if batch.grant or sum(c.account_delta + c.table_after - c.table_before for c in batch.changes):
            raise ValueError("unbalanced journal entry")
        updates = {}
        for c in batch.changes:
            old = self.views.get(c.uid)
            if (c.account_before is None or c.account_before + c.account_delta < 0 or c.table_after < 0
                    or (old and (old.table != c.table_before or old.points != c.account_before))):
                raise ValueError("invalid journal balance chain")
            updates[c.uid] = BalanceView(names[c.uid], c.account_before + c.account_delta, c.table_after)
        self.seq += 1
        path = self.directory / f"{self.seq:020d}.txn"
        raw = _SETTLEMENT.dump_json(batch)
        data = json.dumps(dict(version=1, seq=self.seq, crc32=zlib.crc32(raw), payload=raw.decode()),
                          ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) > gameconfig.JOURNAL_MAX_BYTES:
            self._blocked = True
            log.critical("journal record exceeds hard limit, next_bytes=%d", len(data))
            raise JournalLimitError("single settlement exceeds configured journal size")
        while True:
            self._prune()
            if (len(self.pending) < gameconfig.JOURNAL_MAX_RECORDS
                    and len(self._recent) < gameconfig.JOURNAL_MAX_PER_MINUTE
                    and self.bytes + len(data) <= gameconfig.JOURNAL_MAX_BYTES):
                try:
                    await _disk(_publish, path, data)
                    self._blocked = False
                    break
                except OSError as exc:
                    if not self._blocked:
                        log.critical("journal unavailable errno=%s", exc.errno)
            if not self._blocked:
                log.critical("financial publication paused, journal full or unavailable, next_bytes=%d", len(data))
            self._blocked = True
            self._alarm()
            await asyncio.sleep(gameconfig.JOURNAL_RETRY_MS / 1000)

        # 从登记待写到调用方发布 World 之间没有 await。
        item = _Pending(batch, path, len(data), asyncio.Event())
        self._recent.append(time.monotonic())
        self.pending.append(item)
        self.bytes += len(data)
        self.views.update(updates)
        self._latest.update(dict.fromkeys(updates, item))
        self._wake.set()
        self._alarm()

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            item = self.pending[0]
            try:
                async with asyncio.timeout(max(1, gameconfig.DB_DRAIN_TIMEOUT_MS / 1000)):
                    result = await self.ledger.commit(item.batch)
                if item.path is not None:
                    if not result:
                        raise RuntimeError("unexpected settlement result")
                    await _disk(_remove, item.path)
            except Exception as exc:
                self.failed_at = self.failed_at or time.monotonic()
                self.failures += 1
                if self.failures == 1 or self.failures % gameconfig.DB_WRITE_MAX_RETRY == 0:
                    log.critical("journal flush stalled op=%s error=%s", item.batch.operation_id, type(exc).__name__)
                await asyncio.sleep(gameconfig.JOURNAL_RETRY_MS / 1000)
                continue
            self.failed_at = None
            self.failures = 0
            self.pending.popleft()
            self.bytes -= item.size
            if item.batch.request_id is not None:
                self._grants.discard(item.batch.request_id)
            for change in item.batch.changes:
                if self._latest.get(change.uid) is item:
                    del self._latest[change.uid]
                    del self.views[change.uid]
            if item.batch.hand and self.stats_dirty:
                self.stats_dirty.set()
            if not self.pending:
                self._wake.clear()
            item.done.set()
            self._alarm()
            if item.grant_result is not None and not item.grant_result.done():
                item.grant_result.set_result(result)
            await asyncio.sleep(0)
