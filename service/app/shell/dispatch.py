# dispatch:事件 → 物理落点(见 connection.md「dispatch」)。GameLoop commit 后**同步**派发:
# 只 put_nowait(Sender 队列)/ 调本地快设施(Timer),不 await(守不变量 3)。错误回发同此处。

import asyncio
import logging
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Callable

from app import gameconfig
from app.core.commands import BuyIn, Command, GrantChips, PlayerAction, SetUserStatus
from app.core.domain import World
from app.core.enums import UserStatus
from app.core.errors import Err
from app.core.events import Broadcast, BustTimer, ClearAction, Event, NextHandTimer, Personal, Persist, TurnChanged
from app.core.records import ChipGrantWrite, HandRecordWrite
from app.shell.connection import Connection, ConnectionManager
from app.shell.persist import WriteBuffer
from app.shell.timer import Timer
from app.wire.server import ChipRequestClosed, ErrorMessage, HandStarted, NextHandCountdown, ServerMessage, StateSnapshot

log = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Dispatcher:
    def __init__(
        self,
        world: World,
        conns: ConnectionManager,
        persist: WriteBuffer,
        timer: Timer,
        inbox: "asyncio.Queue[Command]",
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.world = world
        self.conns = conns
        self.persist = persist
        self.timer = timer
        self.inbox = inbox
        self._now = now or _utcnow  # 盖 end_time 用的墙钟;可注入供测试定值(core 不读钟,墙钟只在 shell)

    def dispatch(self, ev: Event) -> None:
        match ev:
            case Broadcast(room=r, msg=m):
                if isinstance(m, HandStarted):
                    # 提前开局时客户端随 HandStarted 收起倒计时，服务器也撤掉旧定时器。
                    self.timer.clear_next_hand(r)
                room = self.world.rooms.get(r)  # reduce 可能刚销毁该房(最后一人离开)→ 跳过
                if room is None:
                    return
                for nick in room.users_in_room:  # 逻辑成员 → 按 nick 取连接(OFFLINE/无连接者跳过)
                    conn = self.conns.get(nick)
                    if conn is not None:
                        self._enqueue(conn, m)
            case Personal(nick=n, msg=m):  # 底牌 / StateSnapshot / 离开者回执,按 nick 私发
                conn = self.conns.get(n)
                if conn is not None:
                    if isinstance(m, StateSnapshot):
                        m = self._with_deadlines(m, n)
                    self._enqueue(conn, m)
            case Persist(payload=p):
                # 手牌记录的 end_time 由 shell 在派发本 Persist 时盖墙钟(≈手结束时刻,非 flush 时刻;core 不读钟,见 db.md)。
                if isinstance(p, HandRecordWrite) and p.end_time is None:
                    p = replace(p, end_time=self._now())
                if isinstance(p, ChipGrantWrite) and (not p.grant_key or p.created_at is None):
                    # 加筹码账:盖幂等键(批准申请带 req:<id>,其余 uuid)+ 时间(0115/0117)。重试不会记两次。
                    p = replace(p, grant_key=p.grant_key or uuid.uuid4().hex, created_at=p.created_at or self._now())
                self.persist.put(p)
            case TurnChanged(room=r, acting_nick=n, hand_seq=hs, epoch=e, timeout_s=t):
                # B 组:同步调 Timer。t=None → 行动倒计时(Timer 自取 ACTION_TIMEOUT);发两次表态窗口带自己的长度(0115)
                self.timer.on_turn_changed(r, n, hs, e, t)
            case ClearAction(room=r):
                self.timer.clear_action(r)
            case BustTimer() as bt:
                self.timer.set_bust(bt.room, bt.nick, bt.token, bt.seconds)  # 输光后的决定计时(0125)
            case NextHandTimer() as nh:
                # 两手之间的倒计时(0117):排 / 加 / 撤 Timer,再把「还剩多少」连同谁点了下一手广播给全房
                if not nh.active:
                    self.timer.clear_next_hand(nh.room)
                elif nh.set_seconds is not None:
                    self.timer.set_next_hand(nh.room, nh.token, nh.set_seconds)
                elif nh.add_seconds:
                    self.timer.extend_next_hand(nh.room, nh.token, float(gameconfig.config.NEXT_HAND_EXTEND))
                remaining = self.timer.next_hand_remaining(nh.room, nh.token) if nh.active else 0.0
                self.dispatch(
                    Broadcast(
                        room=nh.room,
                        msg=NextHandCountdown(
                            active=nh.active,
                            remaining_ms=int(remaining * 1000),
                            votes=nh.votes,
                            eligible=nh.eligible,
                        ),
                    )
                )

    def _with_deadlines(self, snap: StateSnapshot, nick: str) -> StateSnapshot:
        # 派发同步发生在 commit 之后。到期命令已入队、尚未被处理时按 0 展示。
        room = self.world.rooms[snap.room]
        update: dict[str, object] = {}
        hand = room.hand
        if hand is not None and (snap.acting_position is not None or snap.rit is not None):
            remaining = self.timer.action_remaining(snap.room, hand.seq, hand.epoch)
            update["remaining_ms"] = int((remaining or 0) * 1000)
        if snap.next_hand is not None and room.next_hand is not None:
            seconds = self.timer.next_hand_remaining(snap.room, room.next_hand.token)
            update["next_hand"] = snap.next_hand.model_copy(update={"remaining_ms": int(seconds * 1000)})
        window = room.busted.get(nick)
        if window is not None:
            remaining = self.timer.bust_remaining(snap.room, nick, window.token)
            update["bust_remaining_ms"] = int((remaining or 0) * 1000)
            update["bust_adding"] = window.adding
        return snap.model_copy(update=update)

    def notify_granted(self, cmd: GrantChips, *, blocked: bool = False) -> None:
        # 申请可能在大厅改名期间获批。按不可变账号匹配在线连接，避免把通知发给新占用旧昵称的人。
        target = self.conns.by_uid(cmd.target_uid)
        admin = self.conns.by_account(gameconfig.config.CHIP_ADMIN_NAME)
        msg = ChipRequestClosed(id=cmd.request_id, nickname=target.nick if target else cmd.target,
                                amount=cmd.amount, outcome="rejected" if blocked else "approved", by=cmd.admin)
        if target is not None:
            self._enqueue(target, msg)
        if admin is not None and admin is not target and gameconfig.is_chip_admin(admin.account):
            self._enqueue(admin, msg)

    def send_error(self, cmd: Command, err: Err) -> None:
        # 业务失败:Err → ErrorMessage 回发**发起连接**(cmd.origin),不广播;系统命令(origin=None)只落日志。
        if cmd.origin is None:
            log.warning("system cmd %s failed: %s %s", type(cmd).__name__, err.code, err.detail)
            return
        conn = self.conns.get(cmd.origin)
        if conn is not None:
            self._enqueue(conn, ErrorMessage.from_err(
                err,
                rejected_turn_id=cmd.turn_id if isinstance(cmd, PlayerAction) else None,
                rejected_buy_in=isinstance(cmd, BuyIn),
                rejected_sit_out=isinstance(cmd, SetUserStatus)
                and cmd.status in (UserStatus.SITTING_OUT, UserStatus.SITTING_IN),
            ))

    def _enqueue(self, conn: Connection, msg: ServerMessage) -> None:
        member = self.world.users.get(conn.nick)
        if conn.uid is not None and member is not None and member.uid != conn.uid:
            log.error("recipient uid mismatch, skipped message")
            return
        try:
            conn.outbound.put_nowait(msg)
        except asyncio.QueueFull:  # ≤20 人正常不会满;满 = 该连接 Sender 卡死(慢客户端)
            log.warning("slow client dropped nick=%s", conn.nick)
            self._drop_connection(conn)

    def _drop_connection(self, conn: Connection) -> None:
        # 慢客户端:停路由到它(unregister)+ 终结它的两条协程 + 投 Disconnect 标 OFFLINE;重连靠 StateSnapshot 补回。
        self.conns.unregister(conn)  # 必须先摘键:Receiver 的 finally 据 is_current 决定投不投 Disconnect,这里已投过
        # 对齐 receiver.py 的退出清理路径(0083 / BUG-6):只 unregister 会留下一条**还活着的**连接——
        # ws 没关、Receiver 还阻塞在 receive,客户端继续发帧就继续往 inbox 投命令(幽灵命令源),
        # 且它重连时同一 nick 会同时挂两个 Receiver。
        # 为什么 cancel Receiver 而不是只关 ws:触发条件正是「读慢写健」的非对称慢客户端——它的下行已经堵住
        # (所以 outbound 才会满),关闭帧同样发不出去,而上行畅通,Receiver 照旧产命令;关 ws 堵不住这个源。
        # cancel 是同步的(只置标志,下个 await 才生效),不违反「dispatch 全程不 await」(不变量 3)。
        if conn.sender_task is not None:
            conn.sender_task.cancel()
        if conn.receiver_task is not None:
            # 其 finally 里 `was_current` 已为 False ⇒ 不会重复投 Disconnect。这一点**靠 receiver.py 那个 finally
            # 全程无 await 撑着**(与本函数一样对事件循环原子):谁先跑,另一边看到的都是「已经不是当前连接」。
            # 往那个 finally 里加任何 await(比如"礼貌地"关一下 ws)就会重新打开窗口、变成双份 Disconnect。
            conn.receiver_task.cancel()
        self.timer.disconnect(conn.nick)
