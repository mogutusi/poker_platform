"""Timer:两表维护 + tick 触发 + epoch staleness 元数据(timer.md)。
用 monkeypatch 控制单调时钟,确定性驱动 tick(不睡眠)。"""

import asyncio

from app.core.commands import BustExpired, Cleanup, Connect, Disconnect, NextHandDue, Timeout
from app.shell import timer as timer_mod
from app.shell.inbox import CommandInbox
from app.shell.timer import Timer


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _timer_with_clock(monkeypatch) -> tuple[Timer, _Clock, "asyncio.Queue"]:
    clock = _Clock()
    monkeypatch.setattr(timer_mod, "now", clock)
    inbox: "asyncio.Queue" = asyncio.Queue()
    return Timer(inbox), clock, inbox


def test_action_timeout_fires_with_full_identity(monkeypatch):
    t, clock, inbox = _timer_with_clock(monkeypatch)
    t.on_turn_changed("r1", "alice", hand_seq=1, epoch=7, timeout_s=15)
    clock.t += 10
    t.tick()
    assert inbox.empty()  # 未到期:不触发
    clock.t += 10  # 共 +20 > 15
    t.tick()
    cmd = inbox.get_nowait()
    assert isinstance(cmd, Timeout) and cmd.nick == "alice" and cmd.epoch == 7 and cmd.origin is None
    # 身份三元组要带齐(0090):room 取排队时的那个房(**不是路由字段**,reduce 只拿它挡跨房陈旧命令),
    # hand_seq 挡跨手撞号 —— 单靠 epoch 分不出「上一手的第 N 回合」和「这一手的第 N 回合」。
    assert cmd.room == "r1" and cmd.hand_seq == 1
    t.tick()
    assert inbox.empty()  # 一次性:触发即删,不重复投


def test_on_turn_changed_same_room_overwrites(monkeypatch):
    # 同房覆盖 = 取消上一回合:新回合 epoch 生效,旧 deadline 不再触发。
    t, clock, inbox = _timer_with_clock(monkeypatch)
    t.on_turn_changed("r1", "alice", hand_seq=1, epoch=1, timeout_s=15)
    t.on_turn_changed("r1", "bob", hand_seq=1, epoch=2, timeout_s=15)
    clock.t += 20
    t.tick()
    cmd = inbox.get_nowait()
    assert cmd.nick == "bob" and cmd.epoch == 2
    assert inbox.empty()  # 只一条(旧的被覆盖)


def test_clear_action_cancels(monkeypatch):
    t, clock, inbox = _timer_with_clock(monkeypatch)
    t.on_turn_changed("r1", "alice", hand_seq=1, epoch=1, timeout_s=15)
    t.clear_action("r1")
    clock.t += 100
    t.tick()
    assert inbox.empty()  # 已清:不触发


def test_arm_cleanup_fires_after_window_and_rearm_overwrites(monkeypatch):
    # 断线装表(0070):arm 后满窗触发 Cleanup;重复 arm(再次断线)覆盖旧到期时刻;一次性触发后表干净。
    t, clock, inbox = _timer_with_clock(monkeypatch)
    t.arm_cleanup("alice")  # fire_at = 1000 + LIVENESS_TIMEOUT(90)
    clock.t += 50
    t.arm_cleanup("alice")  # 重复断线:fire_at = 1050 + 90 = 1140
    clock.t += 50  # t=1100 < 1140
    t.tick()
    assert inbox.empty()  # 覆盖后未到期
    clock.t += 50  # t=1150 > 1140
    t.tick()
    cmd = inbox.get_nowait()
    assert isinstance(cmd, Cleanup) and cmd.nick == "alice" and cmd.origin is None
    clock.t += 1000
    t.tick()
    assert inbox.empty()  # 触发即删,不重复投


def test_cancel_cleanup_removes(monkeypatch):
    # 重连拆表(0070):窗口内重连取消断线倒计时,满窗不触发;未知 nick 幂等无害。
    t, clock, inbox = _timer_with_clock(monkeypatch)
    t.arm_cleanup("alice")
    t.cancel_cleanup("alice")
    t.cancel_cleanup("nobody")  # 在线用户不进表(0070):cancel 未知 nick 无害
    clock.t += 1000
    t.tick()
    assert inbox.empty()


def test_next_hand_countdown_fires_once_and_extends(monkeypatch):
    # 两手之间的倒计时(0117):到点投 NextHandDue(带 token);+10 秒推迟;作废后不再投
    import asyncio

    from app.core.commands import NextHandDue
    from app.shell import timer as tm

    clock = [100.0]
    monkeypatch.setattr(tm, "now", lambda: clock[0])
    q: asyncio.Queue = asyncio.Queue()
    t = tm.Timer(q)
    t.set_next_hand("r1", 3, 15)
    t.extend_next_hand("r1", 3, 10)
    t.extend_next_hand("r1", 2, 99)  # 旧 token:不动
    assert t.next_hand_remaining("r1", 3) == 25
    clock[0] = 120.0
    t.tick()
    assert q.empty()
    clock[0] = 125.0
    t.tick()
    cmd = q.get_nowait()
    assert isinstance(cmd, NextHandDue) and (cmd.room, cmd.token) == ("r1", 3)
    t.tick()
    assert q.empty()


def test_remaining_times_use_matching_identity_and_monotonic_clock(monkeypatch):
    timer, clock, _ = _timer_with_clock(monkeypatch)
    timer.on_turn_changed("r", "a", hand_seq=8, epoch=2, timeout_s=45)
    timer.set_bust("r", "b", token=7, seconds=60)
    clock.t += 40
    assert timer.action_remaining("r", 8, 2) == 5
    assert timer.action_remaining("r", 9, 2) is None
    assert timer.action_remaining("r", 8, 3) is None
    assert timer.bust_remaining("r", "b", 7) == 20
    assert timer.bust_remaining("r", "a", 7) is None
    assert timer.bust_remaining("r", "b", 8) is None
    clock.t += 25
    assert timer.action_remaining("r", 8, 2) == timer.bust_remaining("r", "b", 7) == 0


async def test_full_inbox_retries_all_system_commands_in_order_before_join(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(timer_mod, "now", clock)
    inbox = CommandInbox(maxsize=1)
    timer = Timer(inbox)
    first = Connect(origin=None, nick="first")
    inbox.put_nowait(first)
    timer.disconnect("a")
    timer.on_turn_changed("r", "b", hand_seq=1, epoch=4, timeout_s=15)
    timer.set_bust("r", "c", token=2, seconds=60)
    timer.set_next_hand("other", token=5, seconds=10)
    clock.t += 1000
    timer.tick()
    timer.tick()  # 多次失败也只允许每项投一次
    joined = asyncio.create_task(inbox.join())
    await asyncio.sleep(0)
    for cmd in (
        first,
        Disconnect(origin=None, nick="a"),
        Timeout(origin=None, nick="b", room="r", hand_seq=1, epoch=4),
        BustExpired(origin=None, room="r", nick="c", token=2),
    ):
        assert inbox.get_nowait() == cmd
        assert inbox.full()  # 腾出的空位已在 get 时用于重试，无须等下次 tick
        inbox.task_done()
        await asyncio.sleep(0)
        assert not joined.done()
    due = inbox.get_nowait()
    assert isinstance(due, NextHandDue) and (due.room, due.token) == ("other", 5)
    inbox.task_done()
    assert inbox.get_nowait() == Cleanup(origin=None, nick="a")
    inbox.task_done()
    await asyncio.wait_for(joined, timeout=1)
    timer.tick()
    assert inbox.empty() and inbox.snapshot()["system_retries"] > 0


def test_reconnect_or_new_turn_cancels_deferred_system_command(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(timer_mod, "now", clock)
    inbox = CommandInbox(maxsize=1)
    timer = Timer(inbox)
    inbox.put_nowait(Connect(origin=None, nick="first"))
    timer.disconnect("a")
    timer.on_turn_changed("r", "a", hand_seq=2, epoch=0, timeout_s=5)
    clock.t += 10
    timer.tick()
    timer.cancel_cleanup("a")
    timer.on_turn_changed("r", "b", hand_seq=2, epoch=1, timeout_s=5)
    inbox.get_nowait()
    inbox.task_done()
    assert inbox.empty()
    clock.t += 1000
    timer.tick()
    assert inbox.get_nowait() == Timeout(origin=None, nick="b", room="r", hand_seq=2, epoch=1)
    inbox.task_done()
    assert inbox.empty()
