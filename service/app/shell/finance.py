"""余额事务优先于发布。等待数据库时网络可继续运行，唯一 GameLoop 不处理下一条命令。"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.shell.account_locks import AccountLocks
from app.core.commands import Command, JoinRoom, RoomCreate
from app.db.ledger import Ledger, Settlement
from app.db.queries import load_user_by_nick
from app.shell.recovery import RecoveryFile
from app.shell.journal import SettlementJournal

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LoadRoom(Command):
    """排队的进房意图。等前面的离房、加码事务完成，再读一次账户。"""
    room: str
    create: RoomCreate
    sessions: async_sessionmaker[AsyncSession] = field(repr=False, compare=False)
    account: str | None = field(default=None, repr=False)
    uid: int | None = field(default=None, repr=False)

    async def load(self) -> JoinRoom:
        assert self.origin is not None
        async with asyncio.timeout(max(1.0, gameconfig.DB_DRAIN_TIMEOUT_MS / 1000)):
            row = await load_user_by_nick(self.sessions, self.origin, account=self.account)
        if row is None or (self.uid is not None and row[0] != self.uid):
            raise ValueError("join account unavailable")
        return JoinRoom(self.origin, self.room, row[0], row[1], self.create)


class BalanceWriter:
    def __init__(self, ledger: Ledger, directory: Path | None):
        self.ledger = ledger
        self.stats_dirty: asyncio.Event | None = None
        # 从读取入桌身份和余额到发布 world 之间，禁止并发提现或改昵称。
        self.join_gate = AccountLocks()
        self.file = RecoveryFile(directory, "settlement.json")
        self.journal = SettlementJournal(directory, ledger) if directory is not None else None
        self.buffered = False
        self.views = self.journal.views if self.journal else {}
        self.failed_at: float | None = None
        self.failure_count = 0
        self.in_flight: Settlement | None = None
        self.timeout = max(1.0, gameconfig.DB_DRAIN_TIMEOUT_MS / 1000)
        self.delivery_failed = False

    async def recover(self) -> None:
        if self.file.pending:
            batch = await asyncio.to_thread(self.file.read)
            if not isinstance(batch, Settlement):
                raise ValueError("invalid settlement recovery file")
            await self.ledger.commit(batch)
            await self.file.clear()
        # 即使运行配置改回同步模式，也必须先消费旧的顺序日志。
        if self.journal and (gameconfig.BALANCE_JOURNAL_ENABLED or self.journal.directory.exists()):
            await self.journal.recover()
        count = await self.ledger.refund_tables()
        if count:
            log.warning("refunded %d outstanding table balances on restart", count)

    async def commit(self, batch: Settlement) -> bool | None:
        self.in_flight = batch
        while True:
            try:
                async with asyncio.timeout(self.timeout):
                    applied = await self.ledger.commit(batch)
                if applied and batch.hand is not None and self.stats_dirty is not None:
                    self.stats_dirty.set()
                await self.file.clear()
                self.failed_at = None
                self.failure_count = 0
                self.in_flight = None
                return applied
            except asyncio.CancelledError:
                # 关闭遇到未确认的提交，含数据库可能已成功但客户端未收到回包的情况。
                try:
                    await self.file.save(batch)
                except Exception:
                    log.critical("cannot save unconfirmed settlement during shutdown", exc_info=True)
                raise
            except Exception as exc:
                self.failed_at = self.failed_at or time.monotonic()
                self.failure_count += 1
                if self.failure_count == 1 or self.failure_count % gameconfig.DB_WRITE_MAX_RETRY == 0:
                    # SQL 异常文本可能含牌谱参数，仅记录错误类型和操作号。
                    log.critical("balance commit stalled operation=%s attempts=%d error=%s",
                                 batch.operation_id, self.failure_count, type(exc).__name__)
                if not self.file.pending:
                    try:
                        await self.file.save(batch)
                    except Exception:
                        log.critical("cannot save settlement recovery file", exc_info=True)
                await asyncio.sleep(min(2.0, 0.1 * 2 ** min(5, self.failure_count - 1)))

    async def retry_grants(self, inbox: asyncio.Queue[Command]) -> None:
        # 正常路径由 REST 在提交后立即唤醒。轮询只负责补偿投递失败、进程退出和响应取消。
        while True:
            try:
                async with asyncio.timeout(self.timeout):
                    grants = await self.ledger.pending_grants()
                self.delivery_failed = False
                for cmd in grants:
                    await inbox.put(cmd)
                if grants:
                    await inbox.join()
            except Exception:
                self.delivery_failed = True
                log.error("grant delivery unavailable, will retry", exc_info=True)
            await asyncio.sleep(5)
