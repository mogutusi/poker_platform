# GameLoop:唯一状态写者(见 architecture.md「统一回滚」)。取命令 → 工作副本 reduce →
# 成功 commit + dispatch、失败/异常丢工作副本 + 回发发起人。只有进房和余额事务可异步等待，等待期间仍只保留一个写者。

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from app import gameconfig
from app.core.commands import Command, Connect, GrantChips, JoinRoom
from app.core.domain import World
from app.core.enums import UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, Event
from app.core.reduce import reduce
from app.db.wallet import room_account
from app.shell import world as world_api
from app.shell.dispatch import Dispatcher
from app.shell.finance import BalanceWriter, LoadRoom
from app.shell.journal import JournalLimitError
from app.shell.settlement import prepare
from app.shell.logsetup import bind_log_context, reset_log_context
from app.wire.server import HandEnded, HandStarted

log = logging.getLogger(__name__)


def _event_summary(events: list[Event]) -> str:
    # 事件摘要 = 仅类型计数(脱敏:绝不序列化 payload,见 log.md);如 "Broadcast=2 Personal=1 Persist=1"。
    counts: dict[str, int] = {}
    for ev in events:
        counts[type(ev).__name__] = counts.get(type(ev).__name__, 0) + 1
    return " ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none"


@dataclass
class _Progress:
    awaiting_world: bool = False
    committed: bool = False  # 本条命令的 commit 是否已发生;决定崩溃后能不能对客户端说「world 未动」


class GameLoop:
    def __init__(self, world: World, inbox: "asyncio.Queue[Command]", dispatcher: Dispatcher,
                 balances: BalanceWriter | None = None) -> None:
        self.world = world
        self.inbox = inbox
        self.dispatcher = dispatcher
        self.balances = balances
        self._accounts: dict[int, str] = {}  # 入房时已验证的登录名，仅用于确认缓存归属

    async def run(self) -> None:
        # 非空的 Queue.get 通常直接返回。连续消费约 4ms 后给定时器和网络一次调度机会。
        deadline = time.monotonic() + gameconfig.GAME_LOOP_SLICE_MS / 1000
        while True:
            cmd = await self.inbox.get()
            try:
                await self.handle(cmd)
            finally:
                self.inbox.task_done()
            if time.monotonic() >= deadline:
                if not self.inbox.empty():
                    await asyncio.sleep(0)
                deadline = time.monotonic() + gameconfig.GAME_LOOP_SLICE_MS / 1000

    def _join_or_resume(self, intent: LoadRoom, join: JoinRoom) -> JoinRoom | Connect:
        # 复用大厅连接时，游戏页可能错过连接建立时的快照。仍按正常进房流程校验账号，
        # 只给同一账号在原桌的在线成员补发私有快照，不重载余额或恢复离线座位。
        nick = join.origin
        if intent.account is None or nick is None:
            return join
        member = self.world.users.get(nick)
        if member is None or member.room != join.room:
            return join
        if member.uid != join.uid:
            raise ValueError("join account mismatch")
        room = self.world.rooms[join.room]
        if room.users_in_room.get(nick, UserStatus.OFFLINE) is UserStatus.OFFLINE:
            return join
        return Connect(origin=nick, nick=nick)

    async def handle(self, cmd: Command) -> None:
        # SQL 和内存提交后发生异常时不能对客户端谎报失败。
        progress = _Progress()  # 异常逃逸时拿不到返回值,只能靠这个可变标记把「commit 是否已发生」带出来
        try:
            if isinstance(cmd, (LoadRoom, JoinRoom)) and self.balances is not None:
                uid = cmd.uid
                if uid is None:
                    # 仅内部调用可能缺 uid。锁内重新载入余额，网络入口携带已验证的 uid。
                    assert isinstance(cmd, LoadRoom)
                    uid = (await cmd.load()).uid
                gate = self.balances.join_gate.for_uid(uid)
                try:
                    async with asyncio.timeout(gameconfig.JOIN_LOCK_TIMEOUT_MS / 1000):
                        await gate.acquire()
                except TimeoutError:
                    self.dispatcher.send_error(cmd, Err(ErrorCode.RATE_LIMITED, "账户操作处理中，请稍后重新入房"))
                    return
                try:
                    account = cmd.account if isinstance(cmd, LoadRoom) else None
                    view = self.balances.views.get(uid)
                    bound = account is not None and self._accounts.get(uid) == account
                    member = self.world.users.get(cmd.origin)
                    if bound and member and member.uid == uid:
                        # 重进原桌只需当前权威快照，不重新装载数据库余额。
                        points, withdrawing, granting = member.points, False, False
                    elif bound and view is not None and view.nickname == cmd.origin:
                        # 真实入口已校验 WS 身份。在待写期间该 uid 禁止改名、提现或发放。
                        points, withdrawing, granting = view.points, False, False
                    else:
                        try:
                            # 只给入房只读查询限时。余额事务的提交结果不能因超时而被当成失败。
                            async with asyncio.timeout(gameconfig.JOIN_READ_TIMEOUT_MS / 1000), self.balances.ledger.sessions() as db:
                                points, withdrawing, granting = await room_account(db, uid, cmd.origin, account)
                        except ValueError:
                            self.dispatcher.send_error(cmd, Err(ErrorCode.INVALID_MESSAGE, "账户信息已变更，请重新入房"))
                            return
                        except TimeoutError:
                            self.dispatcher.send_error(cmd, Err(ErrorCode.RATE_LIMITED, "账户读取繁忙，请稍后重新入房"))
                            return
                    if withdrawing:
                        self.dispatcher.send_error(cmd, Err(ErrorCode.WITHDRAWAL_ACTIVE, "提现期间不能入桌"))
                        return
                    if granting:
                        self.dispatcher.send_error(cmd, Err(ErrorCode.CHIP_REQUEST_PENDING, "筹码申请或发放中，暂时无法入房"))
                        return
                    if account is not None:
                        active = {u.uid for u in self.world.users.values()} | self.balances.views.keys()
                        self._accounts = {i: name for i, name in self._accounts.items() if i in active}
                        self._accounts[uid] = account
                    if view is not None:
                        points = view.points
                    join = JoinRoom(cmd.origin, cmd.room, uid, points, cmd.create)
                    cmd = self._join_or_resume(cmd, join) if isinstance(cmd, LoadRoom) else join
                    await self._handle(cmd, progress)
                    return
                finally:
                    gate.release()
            if isinstance(cmd, LoadRoom):
                cmd = self._join_or_resume(cmd, await cmd.load())
            await self._handle(cmd, progress)
        except JournalLimitError:
            raise
        except Exception:
            if progress.awaiting_world:
                log.critical("durable transaction could not publish World, stopping consumer for recovery")
                raise
            # 关联字段显式写进消息:本兜底在 `bind_log_context` 之外(checkout 也要罩住),
            # contextvar 此刻可能已复原或根本没绑上,只靠 filter 会打出一条 `cmd_type=<MISSING>` 的瞎日志。
            if progress.committed:
                log.critical(
                    "world committed but side effects incomplete cmd_type=%s nick=%s",
                    type(cmd).__name__, cmd.origin, exc_info=True,
                )
                return
            log.exception(
                "command handling crashed before commit cmd_type=%s nick=%s", type(cmd).__name__, cmd.origin
            )
            try:
                self.dispatcher.send_error(cmd, Err(ErrorCode.INTERNAL, "command handling internal error"))
            except Exception:  # 回发本身再崩:吞掉,绝不让兜底自己杀掉 GameLoop
                log.exception("failed to report internal error to origin")

    async def _handle(self, cmd: Command, progress: "_Progress") -> None:
        # checkout → reduce → commit/discard → dispatch。
        # 日志挂此边界(log.md):命令进→事件出全程可见,无需在 reduce 分支里插 log(core 零日志,守不变量 1)。
        work = world_api.checkout(self.world, cmd)  # ① 解析目标房 + 房间副本和用户读写视图
        work.processed_at = datetime.now(timezone.utc)
        hand = work.room.hand if work.room is not None else None
        token = bind_log_context(  # 关联字段:本命令处理期间所有 GameLoop 日志自动带上(contextvars 随协程传播)
            cmd_type=type(cmd).__name__,
            nick=cmd.origin,
            room=work.room_name,
            hand_seq=hand.seq if hand is not None else None,
            hand_epoch=hand.epoch if hand is not None else None,
        )
        try:
            log.debug("cmd received")
            try:
                events, err = reduce(work, cmd)  # ② 同步,只改副本
            except Exception:  # 未预期 bug:丢工作副本,归一为 INTERNAL 回发(architecture.md 错误处理)
                log.exception("reduce crashed")  # ERROR + traceback;工作副本已丢、world 未动
                self.dispatcher.send_error(cmd, Err(ErrorCode.INTERNAL, "reduce internal error"))
                return
            if err is not None:  # ③ 业务失败:不 commit,world 一字节未动
                log.warning("cmd rejected: code=%s detail=%s", err.code.value, err.detail)  # 预期内 → WARNING 非 ERROR
                self.dispatcher.send_error(cmd, err)
                return
            if self.balances is not None:
                batch, events = prepare(self.world, work, cmd, events)
                journal = self.balances.journal if self.balances.buffered else None
                if batch is not None and journal is not None:
                    if isinstance(cmd, GrantChips):
                        # 发放只影响离桌账户，已有 issuing 任务。提交或拒绝后再通知。
                        def notify(result: bool | None) -> None:
                            if result is not False:
                                self.dispatcher.notify_granted(cmd, blocked=result is None)
                        journal.grant(batch, notify)
                        return
                    await journal.append(batch, {u.uid: name for name, u in self.world.users.items()})
                    progress.awaiting_world = True
                elif batch is not None:
                    applied = await self.balances.commit(batch)
                    if applied is None and isinstance(cmd, GrantChips):
                        self.dispatcher.notify_granted(cmd, blocked=True)
                    if not applied:
                        return  # 已完成的申请被再次投递，整个副本和推送都丢弃
                    progress.awaiting_world = True
            world_api.commit(self.world, work)
            progress.awaiting_world = False
            progress.committed = True
            self._audit_applied(events)
            for ev in events:
                try:
                    self.dispatcher.dispatch(ev)  # 只 put_nowait / 调本地快设施
                except Exception:
                    # 逐事件隔离，单条推送失败不能阻断后续计时器。
                    log.exception("dispatch failed for %s", type(ev).__name__)
            if self.balances is not None and isinstance(cmd, GrantChips):
                self.dispatcher.notify_granted(cmd)
        finally:
            reset_log_context(token)  # 复原关联字段,不跨命令泄漏

    def _audit_applied(self, events: list[Event]) -> None:
        # 提交后审计:手牌里程碑 INFO(只记 type 字面量,无 payload)+ 事件类型计数 DEBUG。
        if log.isEnabledFor(logging.INFO):
            for ev in events:
                if isinstance(ev, Broadcast) and isinstance(ev.msg, (HandStarted, HandEnded)):
                    log.info("hand milestone: %s", ev.msg.type)
        if log.isEnabledFor(logging.DEBUG):
            log.debug("cmd applied: %s", _event_summary(events))
