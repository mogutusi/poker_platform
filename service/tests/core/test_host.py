"""每个非空房一位主持、命令串行交接、准备绑定房规。"""

import pytest

from app.core.commands import (
    BuyIn, Cleanup, Connect, Disconnect, ExtendNextHand, JoinRoom, LeaveRoom, NextHandDue, NextHandVote,
    RoomCreate, SetAutoNext, SetBuyIn, SetBuyInLimits, SetPaused, SetSevenDeuce, SetSmallBlind,
    SetUserStatus, SitDown, StartHand, TransferHost,
)
from app.core.domain import NextHand, World
from app.core.enums import PlayerActionType, UserStatus
from app.core.errors import ErrorCode
from app.core.events import Broadcast, NextHandTimer, Personal
from app.wire.server import HostChanged, RoomConfigChanged, StateSnapshot, TablePauseChanged
from tests.builders import DECK, T0, act, make_table, run, seat


def _join(nick, uid, room="r1"):
    return JoinRoom(nick, room, uid, 500, RoomCreate(1, 100, 6))


def _ok(world, cmd):
    _, events, err = run(world, cmd)
    assert err is None
    for room in world.rooms.values():
        assert room.host in room.users_in_room
        active = {n for n, status in room.users_in_room.items() if status != UserStatus.OFFLINE} - room.leaving
        assert not active or room.host in active
    return events


def _snap(events):
    return next(e.msg for e in events if isinstance(e, Personal) and isinstance(e.msg, StateSnapshot))


def _hosts(events):
    return [e.msg.host for e in events if isinstance(e, Broadcast) and isinstance(e.msg, HostChanged)]


def test_first_member_reassignment_and_room_destruction():
    world = World()
    assert _snap(_ok(world, _join("Z", 1))).host == "Z"
    assert _snap(_ok(world, _join("B", 2))).host == "Z"
    _ok(world, _join("A", 3))
    assert _snap(_ok(world, _join("C", 4, room="r2"))).host == "C"
    # 观众掉线立即离房。接任按加入顺序，与昵称排序、房间和座位无关。
    assert _hosts(_ok(world, Disconnect(None, "Z"))) == ["B"]
    assert _hosts(_ok(world, LeaveRoom("B"))) == ["A"]
    _ok(world, LeaveRoom("A"))
    assert set(world.rooms) == {"r2"} and world.rooms["r2"].host == "C"
    assert _snap(_ok(world, _join("B", 2))).host == "B"


def test_displacement_disconnect_all_offline_and_first_reconnect():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    takeover = _ok(world, Connect(None, "A"))
    assert _snap(takeover).host == "A" and not _hosts(takeover)
    assert _hosts(_ok(world, Disconnect(None, "A"))) == ["B"]
    assert _snap(_ok(world, Connect(None, "A"))).host == "B"  # 重连不夺回
    _ok(world, Disconnect(None, "A"))
    _ok(world, Disconnect(None, "B"))
    assert world.rooms["r1"].host == "B"
    assert run(world, SetSmallBlind("B", 5))[2].code is ErrorCode.NOT_ROOM_HOST
    resumed = _ok(world, Connect(None, "A"))
    assert _snap(resumed).host == "A" and _hosts(resumed) == ["A"]
    assert _hosts(_ok(world, Cleanup(None, "B"))) == []
    assert _hosts(_ok(world, Cleanup(None, "A"))) == []  # 旧的清理命令
    _ok(world, Disconnect(None, "A"))
    assert _snap(_ok(world, _join("Z", 3))).host == "Z"


def test_transfer_rechecks_membership_and_authority_at_execution():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    _ok(world, _join("W", 3))
    _ok(world, _join("Z", 4, "r2"))
    _ok(world, Disconnect(None, "B"))
    for target in ("B", "A", "Z", "missing"):
        assert run(world, TransferHost("A", target))[2].code is ErrorCode.HOST_UNAVAILABLE
    assert _hosts(_ok(world, TransferHost("A", "W"))) == ["W"]
    assert run(world, TransferHost("A", "B"))[2].code is ErrorCode.NOT_ROOM_HOST
    assert run(world, SetSmallBlind("A", 7))[2].code is ErrorCode.NOT_ROOM_HOST
    assert _snap(_ok(world, Connect(None, "A"))).host == "W"
    assert world.rooms["r1"].users_in_room["A"] is UserStatus.READY_TO_PLAY


@pytest.mark.parametrize("command", [
    SetSmallBlind, SetBuyIn, SetBuyInLimits, SetSevenDeuce, SetAutoNext,
])
def test_only_host_between_hands_and_only_actual_changes_reset_ready(command):
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    args = (10, 1000) if command is SetBuyInLimits else (True,) if command in (SetSevenDeuce, SetAutoNext) else (8,)
    assert run(world, command("B", *args))[2].code is ErrorCode.NOT_ROOM_HOST
    events = _ok(world, command("A", *args))
    room = world.rooms["r1"]
    assert room.config_version == 1 and room.require_manual_start
    assert set(room.users_in_room.values()) == {UserStatus.SITTING_IN}
    assert isinstance(events[0].msg, RoomConfigChanged) and events[0].msg.config_version == 1
    assert run(world, SetUserStatus("A", UserStatus.READY_TO_PLAY))[2].code is ErrorCode.STALE_CONFIG
    for nick in ("A", "B"):
        _ok(world, SetUserStatus(nick, UserStatus.READY_TO_PLAY, config_version=1))
    assert _ok(world, command("A", *args)) == []  # 原值重发不清准备
    _ok(world, StartHand("B", 1, T0, list(DECK)))  # 开局不要求主持身份
    assert run(world, command("A", *args))[2].code is ErrorCode.HAND_IN_PROGRESS


def test_config_change_cancels_timer_and_invalidates_queued_timeout_until_confirmed():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    room = world.rooms["r1"]
    room.hand_seq = 3
    room.next_hand_delay = 15
    room.next_hand_token = 2
    room.next_hand = NextHand(token=2, votes={"B"})
    events = _ok(world, SetSmallBlind("A", 2))
    assert [e.active for e in events if isinstance(e, NextHandTimer)] == [False]
    assert not _ok(world, NextHandDue(None, "r1", 2, T0))
    snap = _snap(_ok(world, Connect(None, "A")))
    assert snap.config_version == 1 and snap.require_manual_start and snap.next_hand is None
    for nick in ("A", "B"):
        _ok(world, SetUserStatus(nick, UserStatus.READY_TO_PLAY, config_version=1))
        assert world.rooms["r1"].next_hand is None
    _ok(world, StartHand("A", 0, T0, list(DECK)))
    hand = world.rooms["r1"].hand
    assert hand is not None
    actor = hand.players[hand.acting_position].nickname
    _, _, err = act(world, origin=actor, action=PlayerActionType.FOLD)
    assert err is None and world.rooms["r1"].next_hand.token == 3


def test_start_waits_only_for_online_funded_active_seats():
    world = make_table(
        {i: seat(n, 0 if n == "F" else 100) for i, n in enumerate("ABCDEF")},
        statuses={"C": UserStatus.SITTING_IN, "D": UserStatus.SITTING_OUT, "E": UserStatus.OFFLINE,
                  "F": UserStatus.SITTING_IN},
    )
    _ok(world, _join("W", 10))
    assert run(world, StartHand("A", 0, T0))[2].code is ErrorCode.NOT_READY
    assert run(world, SetUserStatus("F", UserStatus.READY_TO_PLAY))[2].code is ErrorCode.NOT_READY
    _ok(world, SetUserStatus("C", UserStatus.READY_TO_PLAY))
    _ok(world, StartHand("B", 1, T0, list(DECK)))
    assert {p.nickname for p in world.rooms["r1"].hand.players} == {"A", "B", "C"}


def test_only_current_host_can_pause_or_resume_and_first_hand_still_needs_start():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    world.rooms["r1"].next_hand_delay = 15
    assert run(world, SetPaused("missing", True))[2].code is ErrorCode.NOT_IN_ROOM
    assert run(world, SetPaused("B", True))[2].code is ErrorCode.NOT_ROOM_HOST
    assert _ok(world, SetPaused("A", True)) == [Broadcast(room="r1", msg=TablePauseChanged(paused=True))]
    assert _ok(world, SetPaused("A", True)) == []
    for cmd in (StartHand("A", 0, T0), StartHand("B", 1, T0), NextHandVote("B", T0), ExtendNextHand("A")):
        assert run(world, cmd)[2].code is ErrorCode.TABLE_PAUSED
    assert _snap(_ok(world, _join("W", 3))).paused
    _ok(world, TransferHost("A", "W"))
    assert run(world, SetPaused("A", False))[2].code is ErrorCode.NOT_ROOM_HOST
    assert _ok(world, SetPaused("W", False)) == [Broadcast(room="r1", msg=TablePauseChanged(paused=False))]
    snap = _snap(_ok(world, Connect(None, "A")))
    assert not snap.paused and snap.next_hand is None and snap.auto_next
    assert not snap.require_manual_start and snap.config_version == 0
    assert all(s.status is UserStatus.READY_TO_PLAY for s in snap.seats)
    _ok(world, StartHand("B", 1, T0, list(DECK)))


@pytest.mark.parametrize("resume_during_hand", [True, False])
def test_pause_during_hand_does_not_touch_play_or_reconnect(resume_during_hand):
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    world.rooms["r1"].next_hand_delay = 12
    _ok(world, StartHand("A", 0, T0, list(DECK)))
    before = _snap(_ok(world, Connect(None, "A")))
    assert run(world, SetPaused("B", True))[2].code is ErrorCode.NOT_ROOM_HOST
    assert _ok(world, SetPaused("A", True)) == [Broadcast(room="r1", msg=TablePauseChanged(paused=True))]
    assert _snap(_ok(world, Connect(None, "A"))) == before.model_copy(update={"paused": True})
    assert _hosts(_ok(world, Disconnect(None, "A"))) == ["B"]
    after = _snap(_ok(world, Connect(None, "A")))
    assert after.paused and after.host == "B" and after.turn_id == before.turn_id
    assert run(world, SetPaused("A", False))[2].code is ErrorCode.NOT_ROOM_HOST
    if resume_during_hand:
        assert _ok(world, SetPaused("B", False)) == [Broadcast(room="r1", msg=TablePauseChanged(paused=False))]
    actor = after.players[after.acting_position].nickname
    _, events, err = act(world, origin=actor, action=PlayerActionType.FOLD)
    assert err is None and world.rooms["r1"].hand is None
    if not resume_during_hand:
        assert not any(isinstance(e, NextHandTimer) for e in events)
        assert world.rooms["r1"].next_hand is None
        events = _ok(world, SetPaused("B", False))
    timer, = [e for e in events if isinstance(e, NextHandTimer)]
    assert timer.active and timer.set_seconds == 12 and timer.votes == ()


def test_paused_roster_changes_do_not_start_countdown_and_rule_change_still_needs_ready():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    room = world.rooms["r1"]
    room.next_hand_delay = 15
    room.hand_seq = 2
    _ok(world, SetPaused("A", True))
    for cmd in (
        _join("C", 3), SitDown("C", 2), BuyIn("C", 2, 100),
        SetUserStatus("B", UserStatus.SITTING_OUT), SetUserStatus("B", UserStatus.SITTING_IN),
        Disconnect(None, "B"), Connect(None, "B"), LeaveRoom("C"), LeaveRoom("A"),
    ):
        assert not any(isinstance(e, NextHandTimer) for e in _ok(world, cmd))
        assert world.rooms["r1"].paused and world.rooms["r1"].next_hand is None
    assert world.rooms["r1"].host == "B"
    _ok(world, _join("D", 4))
    _ok(world, SitDown("D", 0))
    _ok(world, BuyIn("D", 0, 100))
    _ok(world, SetSmallBlind("B", 5))
    assert world.rooms["r1"].paused
    _ok(world, SetPaused("B", False))
    snap = _snap(_ok(world, Connect(None, "D")))
    assert not snap.paused and snap.auto_next and snap.require_manual_start
    assert snap.config_version == 1 and snap.next_hand is None
    assert run(world, StartHand("B", 1, T0))[2].code is ErrorCode.NOT_READY


def test_pause_preserves_manual_only_mode():
    world = make_table({0: seat("A", 100), 1: seat("B", 100)})
    world.rooms["r1"].hand_seq = 2
    _ok(world, SetPaused("A", True))
    _ok(world, SetPaused("A", False))
    snap = _snap(_ok(world, Connect(None, "B")))
    assert not snap.auto_next and snap.next_hand is None
    _ok(world, StartHand("B", 1, T0, list(DECK)))
