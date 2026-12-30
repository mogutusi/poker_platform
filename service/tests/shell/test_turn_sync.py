"""回合身份从真实出站消息获取，重连必须保留原时钟和操作身份。"""

import asyncio
import json
import time
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app import gameconfig
from app.auth.session import SessionStore
from app.core.commands import (
    BuyIn, Connect, Disconnect, JoinRoom, LeaveRoom, NextHandDue, NextHandVote, PlayerAction, SetPaused,
    SetUserStatus, StartHand,
)
from app.core.domain import BustWindow, NextHand
from app.core.enums import HandStatus, PlayerActionType, UserStatus
from app.core.errors import ErrorCode
from app.core.turn import turn_id
from app.shell import timer
from app.shell.inbox import CommandInbox
from app.shell.receiver import _build_join, _frame_to_command, run_receiver
from app.wire import client
from app.wire.server import (
    ErrorMessage, HandStarted, HoleCards, NextHandCountdown, PlayerActed, StateSnapshot, TablePauseChanged, UserStatusChanged,
)
from tests.builders import DECK, T0, make_table, seat
from tests.shell._fakes import Shell, drain, make_conn


def table():
    return Shell(make_table({0: seat("A", 100, new_here=False), 1: seat("B", 100, new_here=False)}, button=1))


def get(conn, kind):
    return next(m for m in drain(conn) if isinstance(m, kind))


async def test_heads_up_two_checks_cannot_cross_the_flop():
    sh = table()
    conn = sh.connect("A", "B")["B"]
    await sh.gameloop.handle(StartHand(origin="A", seat=0, started_at=T0, deck=DECK))
    first = get(conn, HandStarted)
    await sh.gameloop.handle(PlayerAction(
        origin="A", action=PlayerActionType.BET, bet_amount=2, turn_id=first.turn_id,
    ))
    second = get(conn, PlayerActed)
    assert second.turn_id != first.turn_id
    data = json.dumps({"type": "player_action", "action": "check", "turn_id": second.turn_id})

    async def receive():
        return await _frame_to_command(conn, data, sh.conns, sh.persist, None, sh.world)

    check = await receive()
    assert isinstance(check, PlayerAction)
    await sh.gameloop.handle(check)
    flop = get(conn, PlayerActed)
    assert flop.acting_position == second.acting_position and flop.turn_id != second.turn_id
    hand = sh.world.rooms["r1"].hand
    assert hand.status is HandStatus.FLOP
    # 首次检查在入队前，第二次检查覆盖已经在队列中的旧命令。
    assert await receive() is None
    assert get(conn, ErrorMessage).code is ErrorCode.STALE_TURN
    await sh.gameloop.handle(check)
    rejection = get(conn, ErrorMessage)
    assert rejection.code is ErrorCode.STALE_TURN and rejection.rejected_turn_id == second.turn_id
    assert sh.world.rooms["r1"].hand is hand
    assert turn_id("other", hand) != flop.turn_id
    assert turn_id("r1", replace(hand, start_time=T0 + timedelta(seconds=1))) != flop.turn_id
    await sh.gameloop.handle(replace(check, turn_id=flop.turn_id))
    assert get(conn, PlayerActed).acting_position != flop.acting_position


async def test_sit_out_ack_and_snapshot_are_private_until_hand_ends():
    sh = table()
    conns = sh.connect("A", "B")
    await sh.gameloop.handle(StartHand(origin="A", seat=0, started_at=T0, deck=DECK))
    start = get(conns["A"], HandStarted)
    drain(conns["B"])

    await sh.gameloop.handle(SetUserStatus(origin="A", status=UserStatus.SITTING_OUT))
    ack, = drain(conns["A"])
    assert isinstance(ack, UserStatusChanged) and ack.sitting_out_next and ack.status is UserStatus.PLAYING
    assert drain(conns["B"]) == []
    await sh.gameloop.handle(Connect(origin=None, nick="B"))
    assert not get(conns["B"], StateSnapshot).sitting_out_next

    await sh.gameloop.handle(Disconnect(origin=None, nick="A"))
    await sh.gameloop.handle(Connect(origin=None, nick="A"))
    snap = get(conns["A"], StateSnapshot)
    assert snap.sitting_out_next and snap.turn_id == start.turn_id
    # 房主断线还可能触发 HostChanged，其他人应只看到常规的断线/恢复状态。
    offline, restored = (m for m in drain(conns["B"]) if isinstance(m, UserStatusChanged))
    assert not offline.sitting_out_next and not restored.sitting_out_next
    assert offline.status is UserStatus.OFFLINE and restored.status is UserStatus.PLAYING

    await sh.gameloop.handle(PlayerAction(origin="A", action=PlayerActionType.FOLD, turn_id=start.turn_id))
    await sh.gameloop.handle(Connect(origin=None, nick="A"))
    settled = get(conns["A"], StateSnapshot)
    assert not settled.sitting_out_next and settled.hand_status is None
    assert next(s for s in settled.seats if s.nickname == "A").status is UserStatus.SITTING_OUT


async def test_cancel_sit_out_is_private_and_preserves_turn_and_deadline(monkeypatch):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh = table()
    conns = sh.connect("A", "B")
    await sh.gameloop.handle(StartHand(origin="A", seat=0, started_at=T0, deck=DECK))
    start = get(conns["A"], HandStarted)
    await sh.gameloop.handle(SetUserStatus("A", UserStatus.SITTING_OUT, seat=0))
    await sh.gameloop.handle(Disconnect(None, "A"))
    await sh.gameloop.handle(Connect(None, "A"))
    before = get(conns["A"], StateSnapshot)
    assert before.sitting_out_next and before.turn_id == start.turn_id
    drain(conns["B"])
    now += 2
    await sh.gameloop.handle(SetUserStatus("A", UserStatus.SITTING_IN, seat=0, cancel_sit_out=True))
    assert drain(conns["A"]) == [UserStatusChanged(
        nickname="A", status=UserStatus.PLAYING, seat_position=0, new_here=False, sitting_out_next=False,
    )]
    assert drain(conns["B"]) == []
    await sh.gameloop.handle(Connect(None, "A"))
    after = get(conns["A"], StateSnapshot)
    assert after == before.model_copy(update={"remaining_ms": before.remaining_ms - 2000, "sitting_out_next": False})
    await sh.gameloop.handle(PlayerAction(origin="A", action=PlayerActionType.FOLD, turn_id=start.turn_id))
    assert sh.world.rooms["r1"].users_in_room["A"] is UserStatus.SITTING_IN


@pytest.mark.parametrize("cancel_before_settlement, late_cancel", [(True, False), (False, False), (False, True)])
async def test_offline_settlement_and_return_before_countdown_expires(monkeypatch, cancel_before_settlement, late_cancel):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    world = make_table({i: seat(n, 100, new_here=False) for i, n in enumerate("ABC")}, button=2)
    world.rooms["r1"].next_hand_delay = 15
    sh = Shell(world)
    conns = sh.connect("A", "B", "C")
    await sh.gameloop.handle(StartHand("A", 0, T0, DECK))
    await sh.gameloop.handle(PlayerAction(
        origin="A", action=PlayerActionType.FOLD, turn_id=get(conns["A"], HandStarted).turn_id,
    ))
    await sh.gameloop.handle(SetUserStatus("A", UserStatus.SITTING_OUT, seat=0))
    await sh.gameloop.handle(Disconnect(None, "A"))
    if cancel_before_settlement:
        await sh.gameloop.handle(Connect(None, "A"))
        await sh.gameloop.handle(SetUserStatus("A", UserStatus.SITTING_IN, seat=0, cancel_sit_out=True))
        await sh.gameloop.handle(Disconnect(None, "A"))
    await sh.gameloop.handle(PlayerAction(
        origin="B", action=PlayerActionType.FOLD, turn_id=turn_id("r1", world.rooms["r1"].hand),
    ))
    assert get(conns["B"], NextHandCountdown).eligible == ("B", "C")
    now += 5
    drain(conns["A"])
    await sh.gameloop.handle(Connect(None, "A"))
    snap = get(conns["A"], StateSnapshot)
    assert not snap.sitting_out_next and snap.next_hand.remaining_ms == 10000
    if cancel_before_settlement:
        assert snap.seats[0].status is UserStatus.SITTING_IN
    else:
        assert snap.seats[0].status is UserStatus.SITTING_OUT
        # 正常回来与结算之前已发出的撤销都应立即加入本轮，不延长剩余时间。
        await sh.gameloop.handle(SetUserStatus("A", UserStatus.SITTING_IN, seat=0, cancel_sit_out=late_cancel))
        assert get(conns["A"], UserStatusChanged).status is UserStatus.SITTING_IN
    countdown = get(conns["B"], NextHandCountdown)
    assert countdown.eligible == ("A", "B", "C") and countdown.remaining_ms == 10000
    now += 10
    sh.timer.tick()
    due, = sh.inbox_drain()
    await sh.gameloop.handle(due)
    assert {p.nickname for p in get(conns["A"], HandStarted).players} == {"A", "B", "C"}


@pytest.mark.parametrize("status, expected", [
    (UserStatus.SITTING_OUT, True), (UserStatus.SITTING_IN, True),
    (UserStatus.WATCHING, False), (UserStatus.READY_TO_PLAY, False),
])
async def test_sit_out_rejection_is_scoped_to_status_request(status, expected):
    sh = table()
    conns = sh.connect("A", "B")
    # 不在房间，所有 SetUserStatus 均被拒绝。
    conn = sh.connect("C")["C"]
    await sh.gameloop.handle(SetUserStatus(origin="C", status=status))
    rejection = get(conn, ErrorMessage)
    assert rejection.code is ErrorCode.NOT_IN_ROOM and rejection.rejected_sit_out is expected
    assert not rejection.rejected_buy_in and rejection.rejected_turn_id is None
    assert drain(conns["A"]) == drain(conns["B"]) == []


@pytest.mark.parametrize("rit", [False, True])
async def test_reconnect_keeps_remaining_time_and_turn(monkeypatch, rit):
    now = 5.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh = table()
    conn = sh.connect("A")["A"]
    await sh.gameloop.handle(StartHand(origin="A", seat=0, started_at=T0, deck=DECK))
    start = get(conn, HandStarted)
    hand = sh.world.rooms["r1"].hand
    if rit:
        hand.rit_pending = {"A", "B"}
        hand.rit_yes = {"B"}
        hand.acting_position = None
    sh.timer.on_turn_changed("r1", "*rit*" if rit else "A", hand.seq, hand.epoch, 12 if rit else 45)
    await sh.gameloop.handle(Disconnect(origin=None, nick="A"))
    now += (12 if rit else 45) - 3.25
    await sh.gameloop.handle(Connect(origin=None, nick="A"))
    snap = get(conn, StateSnapshot)
    assert snap.remaining_ms == 3250
    assert snap.turn_id == (None if rit else start.turn_id)
    if rit:
        assert snap.rit.agreed == ("B",)
    now += 3.5
    await sh.gameloop.handle(Connect(origin=None, nick="A"))
    assert get(conn, StateSnapshot).remaining_ms == 0


async def test_authenticated_same_room_rejoin_resends_only_own_snapshot(monkeypatch):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh = table()
    conns = sh.connect("A", "B")
    conn = conns["A"]
    _, conn.session = SessionStore(gameconfig.SESSION_TTL_SECONDS).create(
        "account-a", "A", time.time(), uid=sh.world.users["A"].uid
    )
    await sh.gameloop.handle(StartHand(origin="A", seat=0, started_at=T0, deck=DECK))
    await sh.gameloop.handle(Connect(origin=None, nick="A"))
    first = get(conn, StateSnapshot)  # 大厅尚未订阅牌桌消息
    drain(conns["B"])
    member = sh.world.users["A"]
    lookup = AsyncMock(return_value=(member.uid, member.points + 100))
    monkeypatch.setattr("app.shell.finance.load_user_by_nick", lookup)
    now += 3
    await sh.gameloop.handle(_build_join(conn, client.JoinRoom(room="r1"), None))
    lookup.assert_awaited_once_with(None, "A", account="account-a")
    assert first.your_hole_cards and first.turn_id
    assert drain(conn) == [first.model_copy(update={"remaining_ms": first.remaining_ms - 3000})]
    assert not drain(conns["B"])
    assert sh.world.users["A"] == member


@pytest.mark.parametrize("case", ["missing", "wrong_uid", "other_room", "offline"])
async def test_load_room_cannot_resume_another_membership(monkeypatch, case):
    sh = table()
    conn = sh.connect("A")["A"]
    _, conn.session = SessionStore(gameconfig.SESSION_TTL_SECONDS).create(
        "account-a", "A", time.time(), uid=sh.world.users["A"].uid
    )
    if case == "offline":
        await sh.gameloop.handle(Disconnect(origin=None, nick="A"))
        drain(conn)
    room = sh.world.rooms["r1"]
    uid = sh.world.users["A"].uid
    row = None if case == "missing" else (uid + (case == "wrong_uid"), 100)
    monkeypatch.setattr("app.shell.finance.load_user_by_nick", AsyncMock(return_value=row))
    target = "r2" if case == "other_room" else "r1"
    await sh.gameloop.handle(_build_join(conn, client.JoinRoom(room=target), None))
    [error] = drain(conn)
    assert isinstance(error, ErrorMessage)
    expected = ErrorCode.INTERNAL if case in ("missing", "wrong_uid") else ErrorCode.ALREADY_IN_ROOM
    assert error.code is expected
    assert sh.world.rooms["r1"] is room


def countdown_table(nicks):
    sh = Shell(make_table(
        {i: seat(n, 100, new_here=False) for i, n in enumerate(nicks)},
        statuses={n: UserStatus.SITTING_IN for n in nicks},
    ))
    room = sh.world.rooms["r1"]
    room.hand_seq = 1
    room.next_hand_delay = 15
    room.next_hand_token = 7
    room.next_hand = NextHand(token=7)
    sh.timer.set_next_hand("r1", 7, 15)
    return sh, sh.connect(*nicks)


@pytest.mark.parametrize("sit_out_first", [False, True])
async def test_five_ready_at_six_seat_table_start_as_soon_as_sixth_sits_out(sit_out_first):
    sh, conns = countdown_table("ABCDEF")
    sit_out = SetUserStatus("F", UserStatus.SITTING_OUT, seat=5)
    votes = [NextHandVote(n, T0) for n in "ABCDE"]
    for cmd in ([sit_out, *votes] if sit_out_first else [*votes, sit_out]):
        assert sh.world.rooms["r1"].hand is None
        await sh.gameloop.handle(cmd)

    room = sh.world.rooms["r1"]
    assert room.hand is not None and room.next_hand is None
    assert room.users_in_room["F"] is UserStatus.SITTING_OUT
    assert room.seats[5].points == 100
    assert not any(isinstance(m, HoleCards) for m in drain(conns["F"]))
    assert sh.timer.next_hand_remaining("r1", 7) == 0
    messages = drain(conns["A"])
    started, = [m for m in messages if isinstance(m, HandStarted)]
    assert started.hand_seq == 2 and {p.nickname for p in started.players} == set("ABCDE")
    assert not any(isinstance(m, NextHandCountdown) and m.active and m.votes == m.eligible for m in messages)
    await sh.gameloop.handle(NextHandDue(None, "r1", 7, T0))
    assert sh.world.rooms["r1"].hand_seq == 2 and not drain(conns["A"])


@pytest.mark.parametrize("exit_cmd", [LeaveRoom("C"), Disconnect(None, "C"), SetUserStatus("C", UserStatus.WATCHING)])
async def test_last_unready_player_exits_before_deadline(exit_cmd):
    sh, conns = countdown_table("ABC")
    for n in "AB":
        await sh.gameloop.handle(NextHandVote(n, T0))
    await sh.gameloop.handle(exit_cmd)
    assert {p.nickname for p in get(conns["A"], HandStarted).players} == {"A", "B"}


async def test_sit_out_drops_own_vote_without_resetting_other_votes_or_deadline(monkeypatch):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh, conns = countdown_table("ABC")
    for n in "AB":
        await sh.gameloop.handle(NextHandVote(n, T0))
    drain(conns["A"])
    now += 5
    await sh.gameloop.handle(SetUserStatus("B", UserStatus.SITTING_OUT, seat=1))
    waiting = get(conns["A"], NextHandCountdown)
    assert waiting.eligible == ("A", "C") and waiting.votes == ("A",)
    await sh.gameloop.handle(SetUserStatus("B", UserStatus.SITTING_IN, seat=1))
    waiting = get(conns["A"], NextHandCountdown)
    assert waiting.eligible == ("A", "B", "C") and waiting.votes == ("A",)
    assert waiting.remaining_ms == 10000


async def test_pause_cancels_countdown_and_resume_ignores_old_votes_and_timeouts(monkeypatch):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh = table()
    conns = sh.connect("A", "B")
    room = sh.world.rooms["r1"]
    room.hand_seq = 1
    room.next_hand_token = 7
    room.next_hand = NextHand(token=7, votes={"A"})
    room.next_hand_delay = 15
    sh.timer.set_next_hand("r1", 7, 15)
    stale = NextHandDue(None, "r1", 7, T0)

    await sh.gameloop.handle(SetPaused("A", True))
    for conn in conns.values():
        paused, cancelled = drain(conn)
        assert paused == TablePauseChanged(paused=True)
        assert isinstance(cancelled, NextHandCountdown) and not cancelled.active
    assert sh.timer.next_hand_remaining("r1", 7) == 0
    await sh.gameloop.handle(stale)
    now += 20
    sh.timer.tick()
    assert sh.inbox_drain() == []
    await sh.gameloop.handle(Connect(None, "B"))
    snap = get(conns["B"], StateSnapshot)
    assert snap.paused and snap.next_hand is None and snap.auto_next

    await sh.gameloop.handle(SetPaused("A", False))
    for conn in conns.values():
        resumed, countdown = drain(conn)
        assert resumed == TablePauseChanged(paused=False)
        assert countdown.remaining_ms == 15000 and countdown.active and countdown.votes == ()
    await sh.gameloop.handle(stale)
    await sh.gameloop.handle(NextHandVote("B", T0))
    assert get(conns["B"], NextHandCountdown).votes == ("B",)
    now += 5
    await sh.gameloop.handle(SetPaused("A", False))
    assert sh.timer.next_hand_remaining("r1", 8) == 10
    now += 10
    sh.timer.tick()
    due, = sh.inbox_drain()
    assert isinstance(due, NextHandDue) and due.token == 8
    await sh.gameloop.handle(due)
    assert get(conns["B"], HandStarted).hand_seq == 2


async def test_next_hand_and_private_bust_deadlines(monkeypatch):
    now = 10.0
    monkeypatch.setattr(timer, "now", lambda: now)
    sh = table()
    conns = sh.connect("A", "B")
    room = sh.world.rooms["r1"]
    room.next_hand = NextHand(token=7, votes={"A"})
    room.next_hand_delay = 15
    room.busted = {"B": BustWindow(8, adding=True)}
    room.seats[1].points = 0
    sh.timer.set_next_hand("r1", 7, 15)
    sh.timer.set_bust("r1", "B", 8, 60)
    now += 7
    for nick, conn in conns.items():
        await sh.gameloop.handle(Connect(origin=None, nick=nick))
        snap = get(conn, StateSnapshot)
        assert snap.next_hand.remaining_ms == 8000
        assert snap.next_hand.votes == ("A",)
        assert snap.bust_remaining_ms == (53000 if nick == "B" else None)
        assert snap.bust_adding == (nick == "B")


async def test_duplicate_enqueue_and_cancelled_waiter():
    inbox = CommandInbox(maxsize=1)
    start = StartHand(origin="A", seat=0, started_at=T0)
    assert await inbox.offer(start)
    assert not await inbox.offer(replace(start, started_at=T0 + timedelta(seconds=1)))
    buy = BuyIn(origin="B", seat=1, amount=100)
    blocked = asyncio.create_task(inbox.offer(buy))
    await asyncio.sleep(0)
    assert not await inbox.offer(buy)
    blocked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await blocked
    assert await inbox.get() is start
    inbox.task_done()
    assert await inbox.offer(buy)
    assert await inbox.get() is buy
    inbox.task_done()
    await inbox.join()


async def test_rejoin_after_leave_is_a_new_intent():
    inbox = CommandInbox(maxsize=3)
    join = JoinRoom("A", "r1", uid=1, loaded=100)
    assert await inbox.offer(join)
    assert not await inbox.offer(replace(join, loaded=200))
    assert await inbox.offer(LeaveRoom("A"))
    assert await inbox.offer(replace(join, loaded=200))


async def test_takeover_cancels_old_waiting_buy_in(monkeypatch):
    async def skip_catch_up(*args, **kwargs):
        pass

    monkeypatch.setattr("app.shell.receiver.deliver_dm_catch_up", skip_catch_up)
    inbox = CommandInbox(maxsize=1)
    sh = table()
    clock = timer.Timer(inbox)
    old, new = make_conn("A"), make_conn("A")

    def connect(c):
        return asyncio.create_task(run_receiver(c, sh.conns, inbox, clock, None, sh.world, sh.persist))

    old.ws.feed('{"type":"buy_in","seat":0,"amount":25}')
    old_task = connect(old)
    await asyncio.sleep(0)
    assert old.blocked_put is not None
    new_task = connect(new)
    try:
        await asyncio.wait_for(old_task, timeout=1)
        assert old.ws.close_code == 4409
        for _ in range(2):
            # 两次 Connect 之间不能混入旧连接的买入。
            assert isinstance(await asyncio.wait_for(inbox.get(), timeout=1), Connect)
            inbox.task_done()
        assert inbox.empty()
    finally:
        await new.ws.close()
        await asyncio.wait_for(new_task, timeout=1)
