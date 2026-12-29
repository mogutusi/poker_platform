# Timer 周期扫描到期项，成功入队才移除；出现背压就保留原期限再试。
# 行动倒计时按 room 键(reduce 经 TurnChanged 驱动);断线占座窗口按 nick 键(断线装表/重连拆表,0070)。
# 绝不直接改 world、绝不 ws.send;决策时刻只活在 shell(单调时钟,不读墙钟);取消=隐式(staleness 由 reduce 兜)。

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from app import gameconfig
from app.core.commands import BustExpired, Cleanup, Command, Disconnect, NextHandDue, Timeout
from app.shell.inbox import CommandInbox

log = logging.getLogger(__name__)


def now() -> float:
    return time.monotonic()  # 单调时钟(timer.md 许可;不读墙钟免 NTP 误触,且无需运行中事件循环)


@dataclass
class _ActionDeadline:
    nick: str  # 行动者
    hand_seq: int  # 这一手的房内单调号(= hand.seq);与 room/epoch 一起构成 Timeout 的身份(0090)
    epoch: int  # 回合新鲜度判据(= hand.epoch);Timeout 带回,reduce 进门比对挡过期
    fire_at: float  # 到期单调时刻


class Timer:
    def __init__(self, inbox: "asyncio.Queue[Command]") -> None:
        self._inbox = inbox
        self._action: dict[str, _ActionDeadline] = {}  # room → 当前行动倒计时(每房至多一人行动)
        self._liveness: dict[str, float] = {}  # nick → **断线占座窗口**到期时刻(条目只在离线期存在,0070)
        self._next: dict[str, tuple[int, float]] = {}  # room → (倒计时 token, 到期时刻):两手之间(0117)
        self._bust: dict[tuple[str, str], tuple[int, float]] = {}  # (room, nick) → (token, 到期):输光后的决定(0125)
        self._disconnects: dict[str, Disconnect] = {}
        self._next_warning = 0.0

    def set_bust(self, room: str, nick: str, token: int, seconds: float) -> None:
        self._bust[(room, nick)] = (token, now() + seconds)

    def bust_remaining(self, room: str, nick: str, token: int) -> float | None:
        cur = self._bust.get((room, nick))
        if cur is None or cur[0] != token:
            return None
        return max(0.0, cur[1] - now())

    # ── 两手之间的倒计时(0117)──
    def set_next_hand(self, room: str, token: int, seconds: float) -> None:
        self._next[room] = (token, now() + seconds)

    def extend_next_hand(self, room: str, token: int, seconds: float) -> None:
        cur = self._next.get(room)
        if cur is not None and cur[0] == token:
            self._next[room] = (token, cur[1] + seconds)

    def clear_next_hand(self, room: str) -> None:
        self._next.pop(room, None)

    def next_hand_remaining(self, room: str, token: int) -> float:
        cur = self._next.get(room)
        return max(0.0, cur[1] - now()) if cur is not None and cur[0] == token else 0.0

    # ── 游戏层:GameLoop.dispatch 调(reduce 产 TurnChanged / ClearAction)──
    def on_turn_changed(
        self, room: str, nick: str, hand_seq: int, epoch: int, timeout_s: float | None = None
    ) -> None:
        s = gameconfig.ACTION_TIMEOUT if timeout_s is None else timeout_s
        self._action[room] = _ActionDeadline(nick, hand_seq, epoch, now() + s)  # 同房覆盖 = 取消上一回合

    def clear_action(self, room: str) -> None:
        self._action.pop(room, None)  # 手结束:停该房行动倒计时

    def action_remaining(self, room: str, hand_seq: int, epoch: int) -> float | None:
        cur = self._action.get(room)
        if cur is None or cur.hand_seq != hand_seq or cur.epoch != epoch:
            return None
        return max(0.0, cur.fire_at - now())

    # ── 连接层:断线装表、重连拆表(0070 重设计;凡投 Disconnect 处必 arm)──
    # 掉线检测不在这里:传输层(uvicorn 默认 20s 协议 ping)负责发现死连接并令 Receiver 退出;
    # 本表只回答「已断线的人,座位再留多久」。在线用户不进表 ⇒ 无空触发、无「触发即删后断线漏清」坑。
    def arm_cleanup(self, nick: str) -> None:
        self._liveness[nick] = now() + gameconfig.LIVENESS_TIMEOUT  # 断线时刻起算占座窗口

    def disconnect(self, nick: str) -> None:
        # 与摘除连接在同一同步段内完成。满时每个昵称只保留一个待投递项。
        self.arm_cleanup(nick)
        if nick in self._disconnects:
            return
        cmd = Disconnect(origin=None, nick=nick)
        if not self._fire(cmd):
            self._disconnects[nick] = cmd

    def cancel_cleanup(self, nick: str) -> None:
        # 尚未排入 FIFO 的 Disconnect 已过期。已入队的排在新 Connect 之前，依次执行即可。
        self._disconnects.pop(nick, None)
        self._liveness.pop(nick, None)  # 窗口内重连/顶替:拆表;竞态漏拆由 reduce 的 OFFLINE staleness 兜底

    # ── 扫描 ──
    async def run(self) -> None:
        tick = gameconfig.TIMER_TICK_MS / 1000  # 唯一让出点
        while True:
            due = now() + tick
            await asyncio.sleep(tick)
            if isinstance(self._inbox, CommandInbox):
                self._inbox.observe_tick(now() - due)
            self.tick()

    def tick(self) -> None:
        # 满时立刻停止扫描，保留未入队的原条目和身份。Disconnect 必须先于同用户的 Cleanup。
        t = now()
        for nick, cmd in list(self._disconnects.items()):
            if not self._fire(cmd):
                return
            del self._disconnects[nick]
        for room, d in list(self._action.items()):
            if t >= d.fire_at:
                # 带齐身份 (room, hand_seq, epoch):**room 不是路由字段**,reduce 照旧按 nick 解析目标房,
                # 它只用来挡「人已换房」的陈旧命令(见 timer.md 过期防护 / changes/0090)。
                if not self._fire(Timeout(origin=None, nick=d.nick, room=room, hand_seq=d.hand_seq, epoch=d.epoch)):
                    return
                del self._action[room]
        for (room, nick), (token, fire_at) in list(self._bust.items()):
            if t >= fire_at:
                if not self._fire(BustExpired(origin=None, room=room, nick=nick, token=token)):
                    return
                del self._bust[(room, nick)]
        for room, (token, fire_at) in list(self._next.items()):
            if t >= fire_at:
                # 开局时间是墙钟(记进手牌记录),只有 shell 能盖
                due = NextHandDue(origin=None, room=room, token=token, started_at=datetime.now(timezone.utc))
                if not self._fire(due):
                    return
                del self._next[room]
        for nick, fire_at in list(self._liveness.items()):
            if t >= fire_at:
                if not self._fire(Cleanup(origin=None, nick=nick)):
                    return
                del self._liveness[nick]

    def _fire(self, cmd: Command) -> bool:
        try:
            self._inbox.put_nowait(cmd)
            return True
        except asyncio.QueueFull:
            if isinstance(self._inbox, CommandInbox):
                self._inbox.retry_on_space(self.tick)
            t = now()
            if t >= self._next_warning:
                log.critical("inbox full, retaining %s for retry", type(cmd).__name__)
                self._next_warning = t + 5
            return False
