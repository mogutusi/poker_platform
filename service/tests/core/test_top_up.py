"""在真实的 checkout → reduce → commit 路径上验证手尾补码。"""

from dataclasses import replace

import pytest

from app.core.commands import BuyIn, Cleanup, Connect, Disconnect, LeaveRoom, RitVote, SetUserStatus
from app.core.domain import UserState
from app.core.enums import HandStatus, PlayerActionType, PlayerStatus, UserStatus
from app.core.events import Broadcast, NextHandTimer, Persist, Personal
from app.core.records import HandRecordWrite, PointsWrite
from app.core.turn import hand_key
from app.wire.server import BustedPrompt, HandEnded, PlayerBoughtIn, StateSnapshot, TopUpStatus
from tests.builders import act, card, hand_world, make_table, player, run, seat


def _river():
    # A 下注 10 后剩 40，B 剩 100 待行动，C 已弃牌。A 拿 7-2。
    world = hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=(card("7c"), card("2d"))),
            player("B", 100, seat=1, hole=(card("Kc"), card("Ks"))),
            player("C", 10, seat=2, status=PlayerStatus.FOLDED, hole=(card("9c"), card("9d"))),
        ],
        last_bet=10, acting_position=1, contributed={"A": 10, "B": 10, "C": 4},
        flop=(card("Ah"), card("Kd"), card("Qc")), turn=card("2s"), river=card("7h"),
    )
    for nick in world.users:
        world.users[nick] = replace(world.users[nick], points=200)
    return world


def _request(world, nick, amount, version=0):
    hand = world.rooms["r1"].hand
    p = next(p for p in hand.players if p.nickname == nick)
    return BuyIn(origin=nick, seat=p.seat_position, amount=amount, expected_points=p.points,
                 after_hand_id=hand_key("r1", hand), top_up_version=version)


def _ok(world, cmd):
    _, events, err = run(world, cmd)
    assert err is None
    return events


def _personal(events, nick, kind):
    [msg] = [e.msg for e in events if isinstance(e, Personal) and e.nick == nick and isinstance(e.msg, kind)]
    return msg


def _bought(events):
    return {e.msg.nickname: e.msg.amount for e in events
            if isinstance(e, Broadcast) and isinstance(e.msg, PlayerBoughtIn)}


def test_schedule_is_private_reconnectable_versioned_and_does_not_lock_or_bet_more():
    world = _river()
    before = world.rooms["r1"].hand
    request = _request(world, "A", 30)
    events = _ok(world, request)
    ack = _personal(events, "A", TopUpStatus)
    assert (ack.status, ack.amount, ack.version, ack.hand_id) == ("scheduled", 30, 1, request.after_hand_id)
    assert len(events) == 1
    assert world.users["A"].points == 200
    room = world.rooms["r1"]
    assert (room.seats[0].points, room.seats[0].in_game_points) == (0, 60)
    assert (room.hand.epoch, room.hand.acting_position, room.hand.contributed) == (before.epoch, 1, before.contributed)
    assert [(p.points, p.bet_amount) for p in room.hand.players] == [(40, 10), (100, 0), (10, 0)]
    assert run(world, request)[2] is not None
    _ok(world, replace(request, amount=45, top_up_version=1))
    _ok(world, Disconnect(origin=None, nick="A"))
    for nick, expected in [("B", (0, 0)), ("A", (45, 2))]:
        snap = _personal(_ok(world, Connect(origin=None, nick=nick)), nick, StateSnapshot)
        assert snap.hand_id == request.after_hand_id
        assert (snap.top_up_amount, snap.top_up_version) == expected
        assert all(not hasattr(p, "top_up_amount") for p in snap.players)
    cancel = replace(request, amount=0, top_up_version=2)
    ack = _personal(_ok(world, cancel), "A", TopUpStatus)
    assert (ack.status, ack.amount, ack.version) == ("cancelled", 0, 3)
    assert run(world, request)[2] is not None  # 取消后重放旧请求也不能重新预约
    _, events, err = act(world, origin="B", action=PlayerActionType.FOLD)
    assert err is None and not _bought(events)
    assert world.users["A"].points == 200


def test_reject_wrong_seat_stale_hand_stack_and_insufficient_funds_without_changing_reservation():
    world = _river()
    world.users["A"] = replace(world.users["A"], points=35)
    req = _request(world, "A", 25)
    _ok(world, req)
    for fields in (dict(seat=1), dict(after_hand_id="r1:other"), dict(expected_points=41),
                   dict(amount=-1), dict(amount=36)):
        _, events, err = run(world, replace(req, top_up_version=1, **fields))
        assert err is not None and not events
    # 上限看当前实际剩余，不看对手本手投入之前的 110。
    for nick, amount in [("C", 91), ("B", 1)]:
        assert run(world, _request(world, nick, amount))[2] is not None
    _, events, err = act(world, origin="B", action=PlayerActionType.FOLD)
    assert err is None and _bought(events) == {"A": 25}
    assert world.users["A"].points == 10


def test_after_hand_request_never_falls_back_to_immediate_buy_in():
    world = _river()
    delayed = _request(world, "C", 30)
    _, _, err = act(world, origin="B", action=PlayerActionType.FOLD)
    assert err is None and world.rooms["r1"].seats[2].points == delayed.expected_points
    assert run(world, delayed)[2] is not None
    assert world.users["C"].points == 200 and world.rooms["r1"].seats[2].points == 10


def test_cancel_after_further_betting_checks_reservation_version_not_previous_stack():
    world = _river()
    req = _request(world, "A", 30)
    _ok(world, req)
    for nick, amount in [("B", 30), ("A", 50)]:
        _, _, err = act(world, origin=nick, action=PlayerActionType.BET, bet_amount=amount)
        assert err is None
    assert world.rooms["r1"].hand.players[0].points == 0
    # 发出取消时携带的仍是加注之前看到的 40，撤销不需要复用旧筹码。
    events = _ok(world, replace(req, amount=0, top_up_version=1))
    assert _personal(events, "A", TopUpStatus).status == "cancelled"
    assert world.users["A"].points == 200


def test_settle_seven_deuce_before_topping_up_winner_and_folded_player():
    world = _river()
    room = world.rooms["r1"]
    room.seven_deuce = True
    room.buy_in_max = 50
    _ok(world, _request(world, "C", 90))
    _ok(world, _request(world, "A", 60))
    _, events, err = act(world, origin="B", action=PlayerActionType.FOLD)
    assert err is None
    # A 取回 34，再收两份 4；B/C 各扣 4。补码不能排到奖励前，也不能出现在牌谱盈亏里。
    ended = next(e.msg for e in events if isinstance(e, Broadcast) and isinstance(e.msg, HandEnded))
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert [s.points for s in ended.stacks] == [82, 96, 6]
    assert [(p.initial_points, p.final_points) for p in record.participants] == [(60, 82), (110, 96), (14, 6)]
    assert _bought(events) == {"A": 14, "C": 90}
    financial = [type(e.msg) for e in events
                 if isinstance(e, Broadcast) and isinstance(e.msg, (HandEnded, PlayerBoughtIn))]
    assert financial == [HandEnded, PlayerBoughtIn, PlayerBoughtIn]
    assert [s.points for s in world.rooms["r1"].seats[:3]] == [96, 96, 96]
    assert [world.users[n].points for n in "ABC"] == [186, 200, 110]
    result = _personal(events, "A", TopUpStatus)
    assert (result.status, result.requested, result.amount) == ("applied", 60, 14)


@pytest.mark.parametrize("expired", [False, True])
def test_departing_player_is_not_charged_or_counted_for_final_cap(expired):
    world = _river()
    _ok(world, _request(world, "C", 90))
    _ok(world, _request(world, "A", 60))
    _ok(world, LeaveRoom(origin="C"))
    if expired:
        _ok(world, Disconnect(origin=None, nick="B"))
        events = _ok(world, Cleanup(origin=None, nick="B"))
    else:
        events = _ok(world, LeaveRoom(origin="B"))
    assert "B" not in world.users and "C" not in world.users
    assert PointsWrite(uid=2, points=210) in [e.payload for e in events if isinstance(e, Persist)]
    assert not _bought(events)
    assert world.users["A"].points == 200 and world.rooms["r1"].seats[0].points == 74
    assert _personal(events, "A", TopUpStatus).status == "skipped"


@pytest.mark.parametrize("away", [UserStatus.SITTING_OUT, UserStatus.OFFLINE])
def test_retained_seat_receives_top_up_without_resuming_play(away):
    world = _river()
    _ok(world, _request(world, "C", 30))
    if away is UserStatus.OFFLINE:
        _ok(world, Disconnect(origin=None, nick="C"))
    else:
        _ok(world, SetUserStatus(origin="C", seat=2, status=away))
    _, events, err = act(world, origin="B", action=PlayerActionType.FOLD)
    assert err is None and _bought(events) == {"C": 30}
    assert world.rooms["r1"].users_in_room["C"] is away
    assert world.rooms["r1"].seats[2].points == 40 and world.users["C"].points == 170


@pytest.mark.parametrize(("requested", "applied"), [(15, 0), (25, 25), (80, 60)])
def test_busted_allin_uses_initial_limits_and_cannot_raise_another_top_up_cap(requested, applied):
    # D 暂离保座，申请时是最大栈 100。D 离桌后 B 跟注并赢下底池，结算最大栈降到 36。
    world = hand_world(
        [
            player("A", 0, seat=0, bet_amount=10, has_acted=True, status=PlayerStatus.ALLIN,
                   hole=(card("7c"), card("2h"))),
            player("B", 20, seat=1, hole=(card("As"), card("Ah"))),
            player("C", 10, seat=2, status=PlayerStatus.FOLDED),
        ],
        last_bet=10, acting_position=1, contributed={"A": 2, "B": 2, "C": 2},
        flop=(card("Ac"), card("Kd"), card("Qh")), turn=card("2c"), river=card("8d"),
    )
    room = world.rooms["r1"]
    room.buy_in_min, room.buy_in_max, room.next_hand_delay = 20, 60, 15
    room.seats[3] = seat("D", 100)
    room.users_in_room["D"] = UserStatus.SITTING_OUT
    world.users["D"] = UserState(uid=3, nickname="D", points=0, room="r1")
    for nick in "AC":
        world.users[nick] = replace(world.users[nick], points=200)
    _ok(world, _request(world, "A", requested))
    _ok(world, _request(world, "C", 80))
    _ok(world, LeaveRoom(origin="D"))
    _, events, err = act(world, origin="B", action=PlayerActionType.BET, bet_amount=10)
    assert err is None
    room = world.rooms["r1"]
    assert room.hand is None
    assert [s.points for s in room.seats[:3]] == [applied, 36, 36]
    assert world.users["A"].points == 200 - applied and world.users["C"].points == 174
    assert ("A" in room.busted) == (applied == 0)
    assert any(isinstance(e, Personal) and e.nick == "A" and isinstance(e.msg, BustedPrompt)
               for e in events) == (applied == 0)
    assert ("A" in next(e.eligible for e in events if isinstance(e, NextHandTimer))) == (applied > 0)


def test_between_hands_top_up_uses_largest_stack_but_empty_seat_still_uses_room_limits():
    world = make_table({0: seat("A", 20), 1: seat("B", 120), 2: seat("C", 0)})
    world.rooms["r1"].buy_in_max = 50
    for nick in "AC":
        world.users[nick] = replace(world.users[nick], points=200)
    assert run(world, BuyIn(origin="C", seat=2, amount=51))[2] is not None
    assert run(world, BuyIn(origin="A", seat=0, amount=101, expected_points=20))[2] is not None
    cmd = BuyIn(origin="A", seat=0, amount=100, expected_points=20)
    _ok(world, cmd)
    assert run(world, cmd)[2] is not None
    assert world.users["A"].points == 100 and world.rooms["r1"].seats[0].points == 120


def test_run_twice_keeps_reservation_out_of_both_boards_and_applies_only_once():
    world = hand_world(
        [
            player("A", 0, seat=0, status=PlayerStatus.ALLIN, bet_amount=50, has_acted=True,
                   hole=(card("Kc"), card("Ks"))),
            player("B", 50, seat=1, hole=(card("Ac"), card("Ad"))),
        ],
        status=HandStatus.FLOP, last_bet=50, acting_position=1, contributed={"A": 10, "B": 10},
        flop=(card("Ah"), card("Kd"), card("Qc")), deck=[card(c) for c in ("2s", "7h", "3h", "9c")],
    )
    world.users["A"] = replace(world.users["A"], points=100)
    _ok(world, _request(world, "A", 30))
    _, events, err = act(world, origin="B", action=PlayerActionType.BET, bet_amount=50)
    assert err is None and not _bought(events)
    assert not _bought(_ok(world, RitVote(origin="A", agree=True)))
    assert world.users["A"].points == 100
    events = _ok(world, RitVote(origin="B", agree=True))
    assert _bought(events) == {"A": 30}
    assert [s.points for s in world.rooms["r1"].seats[:2]] == [30, 120]
    assert world.users["A"].points == 70
