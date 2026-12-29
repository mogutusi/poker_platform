# delayDB 写缓冲 + 写回协程(db.md):
# - WriteBuffer:双缓冲,状态写按键覆盖(同键只留最新)、事件写逐条追加;两个生产者(GameLoop.dispatch +
#   未来私信路由)同步 put(无 await,守不变量 3)。
# - PersistWriter:唯一消费者,周期「先 swap 同步取走清空,再 await 落库」;失败回灌(更新者优先)、恢复文件、优雅 drain。
#   落库后端抽象在 Persister 协议之后:真实现是 db/orm_persister.OrmPersister(0028 落地,dev 与生产都用它);
#   NullPersister 是协议的空实现,**只给测试用**(生产路径自 0029 起无条件接 OrmPersister)。

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from itertools import batched, chain
from typing import Callable, Protocol

from app import gameconfig
from app.shell.recovery import RecoveryFile
from app.core.events import PersistPayload
from app.core.records import ChipGrantWrite, HandRecordWrite, PointsWrite, ShownCardsWrite
from app.db.dm_records import DMReadCursorWrite, DMWrite

log = logging.getLogger(__name__)
_CHUNK_SIZE = 64

StateKey = tuple[str, ...]  # 状态写覆盖键 = (table, pk...),如 ("user", uid);同键后写盖前写


def _state_key(payload: PersistPayload) -> StateKey | None:
    # 按 db.md「两类写」归类:状态写返回 StateKey(覆盖键)、事件写返回 None(追加)。
    # 新增持久化实体在此登记;拿不准默认事件写(覆盖一个本该追加的实体会静默丢数据,代价更高)。
    match payload:
        case PointsWrite():
            # 全局积分按不可变 uid 覆盖;key 全用 str(匹配 StateKey 类型),真主键在 to_orm 时取 payload.uid 原值。
            return ("user", str(payload.uid))
        case DMReadCursorWrite():
            # 已读游标状态写:按 (reader,peer) 覆盖(同会话后写盖前写,见 messaging.md / changes/0039)。
            # 注意缓冲层照旧「后写覆盖」;**单调性守在落库处**(0098),故同一 flush 窗内的回拨仍会生效(已记档为保守窗口)。
            return ("dm_cursor", str(payload.reader_uid), str(payload.peer_uid))
        case HandRecordWrite():
            return None  # 手牌记录是事件写,逐条追加(dedupe_key 幂等,内存不去重)
        case ChipGrantWrite():
            return None  # 加筹码账是事件写,逐条追加(grant_key 幂等,0115)
        case ShownCardsWrite():
            return None  # 两手之间补亮的牌:事件写,按 (手, 人) 合并(0116)
        case DMWrite():
            return None  # 私信是事件写,逐条追加(dedupe_key=msg_id 幂等;shell 私信路由直 put,见 messaging.md)
        case _:
            log.warning("unknown Persist payload %s, defaulting to event write (append)", type(payload).__name__)
            return None


class WriteBuffer:
    def __init__(self) -> None:
        self._dirty: dict[StateKey, PersistPayload] = {}  # 状态写:同键覆盖,只落最新
        self._appends: list[PersistPayload] = []  # 事件写:逐条追加(DB 侧 dedupe_key 幂等)

    # —— 生产者侧:同步无 await(与 put_nowait 同级,守不变量 3)——
    def put(self, payload: PersistPayload) -> None:
        # 分流:状态写覆盖进 dict(N 次同键变更合成 1 次落库)、事件写追加进 list。
        key = _state_key(payload)
        if key is None:
            self._appends.append(payload)
        else:
            self._dirty[key] = payload

    # —— 消费者侧(PersistWriter):双缓冲,先 swap 同步取走并清空,之后才 await 落库 ——
    def swap(self) -> tuple[dict[StateKey, PersistPayload], list[PersistPayload]]:
        # 取走当前批次并置空:返回的批次成为 PersistWriter 私有局部,await 落库期间 GameLoop 新写进新空缓冲,
        # 既不丢也不混(绝不持缓冲本体跨 await,见 db.md「先 swap 后 await」)。
        dirty, appends = self._dirty, self._appends
        self._dirty, self._appends = {}, []
        return dirty, appends

    def requeue(self, dirty: dict[StateKey, PersistPayload], appends: list[PersistPayload]) -> None:
        # 落库失败整批回灌下周期重试:
        # - 状态写 setdefault(更新者优先):回灌的是旧值,若期间已有更新写则保留新的,绝不旧盖新(db.md 正确性要点)。
        # - 事件写前插:放回缓冲头部重 INSERT,保持「先发生的先落」;失败整批回滚故无重复(dedupe_key 兜底)。
        for key, payload in dirty.items():
            self._dirty.setdefault(key, payload)
        self._appends[:0] = appends

    def is_empty(self) -> bool:
        return not self._dirty and not self._appends

    # —— 只读视图(测试/调试;PersistWriter 走 swap 而非此)——
    def snapshot(self) -> list[PersistPayload]:
        return list(self._dirty.values()) + list(self._appends)

    def __len__(self) -> int:
        return len(self._dirty) + len(self._appends)


class Persister(Protocol):
    # 落库后端缝:把一批写刷进 DB。失败抛异常(PersistWriter 据此整批回灌重试);成功返回 None。
    # 真实现(P4 三)= to_orm + session.merge(UPSERT 状态写)/add(INSERT 事件写)+ commit;一批一个短事务。
    async def flush(
        self, dirty: dict[StateKey, PersistPayload], appends: list[PersistPayload]
    ) -> None: ...

    # 私信保留清理(0041):删「已读且 created_at < cutoff」的私信,返删除行数。DELETE 也是 DB 写、归唯一写者
    # (PersistWriter 周期调,见 db.md 不变量 5);未读永不删、已读未过期留。
    async def cleanup_dms(self, cutoff: datetime) -> int: ...


class NullPersister:
    # dev / 无 DB:不落库,只记日志(dev 端点本就无 DB,见 lifespan)。drain 仍能清空缓冲。
    async def flush(
        self, dirty: dict[StateKey, PersistPayload], appends: list[PersistPayload]
    ) -> None:
        if dirty or appends:
            log.debug("NullPersister dropped %d state writes + %d event writes (dev, no DB)", len(dirty), len(appends))

    async def cleanup_dms(self, cutoff: datetime) -> int:
        return 0  # 无 DB:无可清理


class PersistWriter:
    # 延迟事件的唯一写者。余额事务由 BalanceWriter 负责。
    def __init__(
        self,
        buf: WriteBuffer,
        persister: Persister,
        *,
        recovery: RecoveryFile | None = None,
        flush_interval_s: float | None = None,
        max_retry: int | None = None,
        drain_timeout_s: float | None = None,
        cleanup_interval_s: float | None = None,
        retention_s: float | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.recovery = recovery
        self._buf = buf
        self._persister = persister
        # 可调参数缺省取 gameconfig;测试传小值直驱(同 timer 的 timeout_s 覆盖法,免 monkeypatch 模块常量)。
        self._interval = gameconfig.DB_FLUSH_INTERVAL_MS / 1000 if flush_interval_s is None else flush_interval_s
        self._max_retry = gameconfig.DB_WRITE_MAX_RETRY if max_retry is None else max_retry
        self._drain_timeout = (
            gameconfig.DB_DRAIN_TIMEOUT_MS / 1000 if drain_timeout_s is None else drain_timeout_s
        )
        self._fail_streak = 0  # 达到阈值报警，继续保留并重试
        # 私信保留清理(0041):周期门控 + 保留期 + 注入墙钟(算 cutoff;shell 可读钟,core 才禁)。
        self._cleanup_interval = (
            gameconfig.DM_CLEANUP_INTERVAL_SECONDS if cleanup_interval_s is None else cleanup_interval_s
        )
        self._retention = gameconfig.DM_READ_RETENTION_SECONDS if retention_s is None else retention_s
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._last_cleanup = time.monotonic()  # 启动后等一个周期再首清(monotonic 任何时刻可读、无需 loop)
        # 运行期落库屏障(0073):barrier 登记等待者 + set 唤醒事件,run 提前醒来立即 flush;
        # 等待者在 flush_once「swap 前」被取走,本批 commit 成功即 resolve(登记时刻的待写必在本批或更早)。
        self._wake = asyncio.Event()  # barrier → run 的提前唤醒信号
        self._waiters: list["asyncio.Future[bool]"] = []  # 待「登记后首轮成功 flush」的屏障等待者
        self.wait_settlements = None
        self._in_flight = False  # 一批已 swap 出、commit 未落的在飞窗口(barrier 快路径须看它,缓冲空≠已持久)

    @property
    def failures(self) -> int:
        return self._fail_streak

    async def recover(self) -> None:
        if self.recovery and self.recovery.pending:
            payloads = await asyncio.to_thread(self.recovery.read)
            if not isinstance(payloads, list):
                raise ValueError("invalid delayed recovery file")
            for payload in payloads:
                self._buf.put(payload)
            await self.flush_once()
            if self._fail_streak:
                log.critical("deferred records await replay, continuing retries")

    async def _backup(self) -> None:
        if self.recovery and not self._buf.is_empty():
            try:
                await self.recovery.save(self._buf.snapshot())
            except Exception:
                log.critical("recovery file unavailable, retaining batch in memory", exc_info=True)

    async def run(self) -> None:
        # 主循环:唯一让出点 = 等待(可被 barrier 提前唤醒)+ flush/cleanup 内 await。绝不在此直改 world / 旁路 ws。
        try:
            while True:
                try:
                    # 持续故障时延长重试周期，避免反复重写整份恢复文件。
                    delay = self._interval * 2 ** min(5, self._fail_streak)
                    await asyncio.wait_for(self._wake.wait(), timeout=min(delay, max(10.0, self._interval)))
                except TimeoutError:
                    pass  # 自然周期到点
                self._wake.clear()
                await self.flush_once()
                await self.maybe_cleanup()  # 周期附带私信保留清理(db.md:DELETE 归唯一写者,不另起协程)
        finally:
            # 写者停止(关闭 cancel):挂着的屏障统一 resolve False,免 Receiver 悬死在 barrier 上
            # (其后的落库由 lifespan.stop 的 drain 兜,但对等待者而言「运行期保证」已不成立,fail-closed)。
            for fut in self._waiters:
                if not fut.done():
                    fut.set_result(False)
            self._waiters = []

    async def barrier(self, timeout_s: float | None = None) -> bool:
        # 运行期落库屏障(0073,见 db.md):等「调用时刻已在缓冲/在飞的写」全部落库。
        # True 表示已落库或本就无待写。超时、连续失败或写者停止返回 False，保留未落库数据。
        # 进房已按队列顺序单独读取账户。缺省超时与 drain 共用
        # DB_DRAIN_TIMEOUT_MS(同为「等落库上限」;正常路径 ≤1 个 commit,超时仅 DB 异常时触发)。
        if self._buf.is_empty() and not self._in_flight:
            return True  # 无待写且无在飞批:DB 已追平
        fut: "asyncio.Future[bool]" = asyncio.get_running_loop().create_future()
        self._waiters.append(fut)
        self._wake.set()  # 提前唤醒写者,不等自然周期
        limit = self._drain_timeout if timeout_s is None else timeout_s
        try:
            return await asyncio.wait_for(fut, timeout=limit)
        except TimeoutError:
            self._waiters = [f for f in self._waiters if f is not fut]  # 摘除失效等待者(若仍挂着)
            return False

    async def maybe_cleanup(self) -> None:
        # 周期(DM_CLEANUP_INTERVAL_SECONDS)跑一趟私信保留清理:删「已读且 created_at < now-保留期」的私信(db.md)。
        # best-effort:失败仅 ERROR + 跳过(不回灌——DELETE 幂等,下周期/重启再删),不影响 flush 主职。抽出供直测。
        mono = time.monotonic()
        if mono - self._last_cleanup < self._cleanup_interval:
            return
        self._last_cleanup = mono
        cutoff = self._now() - timedelta(seconds=self._retention)  # now 由 shell 盖墙钟(core 不读钟)
        try:
            deleted = await self._persister.cleanup_dms(cutoff)
        except Exception:
            log.error("dm retention cleanup failed (cutoff=%s)", cutoff, exc_info=True)
            return
        if deleted:
            log.info("dm retention cleanup deleted %d read+expired messages (cutoff=%s)", deleted, cutoff)

    async def flush_once(self) -> bool:
        # 取走一批落库(先 swap 同步取走清空、再 await,绝不持缓冲跨 await,守 db.md 双缓冲)。
        # 成功清失败计数，失败整批回灌并备份。返回是否处理了非空批。
        # 屏障等待者(0073)在 swap **前**取走:其登记时刻的待写必在本批或更早 → 本批 commit 成功即达成;
        # 连续失败达到阈值后唤醒等待方，后台继续重试。
        waiters, self._waiters = self._waiters, []
        if self._buf.is_empty():
            self._resolve(waiters, True)  # 无待写:屏障即达成(单协程写者 ⇒ 此刻必无在飞批)
            return False
        dirty, appends = self._buf.swap()
        self._in_flight = True  # 在飞窗口:缓冲已空但未持久,barrier 快路径据此不放行
        try:
            # 长时间故障可能积压大量私信。每次只在一个短事务内写一小段，
            # 让出前释放连接和写锁，余额事务可以插入。重试时已完成的部分按幂等键去重。
            items = chain(dirty.items(), ((None, event) for event in appends))
            for index, chunk in enumerate(batched(items, _CHUNK_SIZE)):
                if index:
                    await asyncio.sleep(0)
                states = {key: value for key, value in chunk if key is not None}
                events = [value for key, value in chunk if key is None]
                async with asyncio.timeout(max(1.0, self._drain_timeout)):
                    # 补亮依赖对应的牌谱已存在，其他延迟写无需等资金日志。
                    if self.wait_settlements and any(isinstance(e, ShownCardsWrite) for e in (*events, *states.values())):
                        await self.wait_settlements()
                    await self._persister.flush(states, events)
            if self.recovery:
                await self.recovery.clear()
        except asyncio.CancelledError:
            # 关闭取消落在 flush 半途(批已 swap 出、未落库):先回灌再 re-raise,使后续 drain 能补落,
            # 否则这批「已对玩家生效、未落库」的写静默丢失(db.md drain 红线)。drain 在写者 task 收割后单线
            # 跑 flush,无并发竞 swap;重落幂等(状态写 UPSERT 覆盖、事件写 dedupe_key ON CONFLICT)故安全。
            # 等待者交还队首:run 的 finally 统一 resolve False(写者停止,运行期保证不再成立)。
            self._buf.requeue(dirty, appends)
            self._waiters = waiters + self._waiters
            raise
        except Exception:
            self._fail_streak += 1
            self._buf.requeue(dirty, appends)
            self._waiters = waiters + self._waiters
            if self._fail_streak >= self._max_retry:
                self._resolve(self._waiters, False)
                self._waiters.clear()
                if self._fail_streak % self._max_retry == 0:
                    log.critical("delayed writes retained after %d failures, pending=%d",
                                 self._fail_streak, len(self._buf))
            else:
                log.error("delayDB flush failed, batch requeued (streak=%d)", self._fail_streak)
            await self._backup()
            return True
        finally:
            self._in_flight = False
        self._fail_streak = 0
        self._resolve(waiters, True)  # 本批已 commit:登记早于本批 swap 的屏障全部达成
        log.debug("delayDB flushed %d state writes + %d event writes", len(dirty), len(appends))
        return True

    @staticmethod
    def _resolve(waiters: list["asyncio.Future[bool]"], ok: bool) -> None:
        # 唤醒一组屏障等待者;超时侧可能已 cancel 其 future,done 的跳过(0073)。
        for fut in waiters:
            if not fut.done():
                fut.set_result(ok)

    async def drain(self) -> None:
        try:
            await self._drain()
        finally:
            await self._backup()

    async def _drain(self) -> None:
        # 优雅关闭终结 flush:循环 flush 直到缓冲空或超 DB_DRAIN_TIMEOUT_MS;超时将未完成批次留给下一次启动。
        # swap 一次取走整批 ⇒ 成功的 flush_once 一轮即清空;只有失败回灌才使缓冲仍非空、需重试。
        deadline = time.monotonic() + self._drain_timeout
        while not self._buf.is_empty():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log.critical("delayDB drain timed out, %d unwritten records awaiting recovery", len(self._buf))
                return
            try:
                # deadline 必须罩住 flush 本身(0074·D):只在循环顶部判时刻,遇「DB 无响应/锁等待致单次 commit
                # 永不返回」时根本走不到下一次判断 → drain 无限挂 → DevShell.stop() 永不返回、进程无法优雅退出
                # (db.md 承诺的「有界、超 DB_DRAIN_TIMEOUT_MS 放弃」形同虚设)。超时即放弃这批:wait_for 取消
                # flush_once,其 CancelledError 臂已把批回灌(不静默丢),进程随后退出。
                await asyncio.wait_for(self.flush_once(), timeout=remaining)
            except TimeoutError:
                log.critical(
                    "delayDB drain timed out mid-flush, %d unwritten records awaiting recovery",
                    len(self._buf),
                )
                return
            if not self._buf.is_empty():
                # 仍非空 = 刚才落库失败回灌 → 按落库周期节流重试,防紧自旋 + 日志刷屏;
                # 节流也须受 deadline 约束,否则大 interval 会把总耗时拖过上限。
                await asyncio.sleep(max(0.0, min(self._interval, deadline - time.monotonic())))
