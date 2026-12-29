"""从实际下注推进到河牌结算，核对公开顺序与牌谱中的可见底牌。"""

import pytest

from app.core.commands import LeaveRoom, ShowCards
from app.core.enums import HandStatus, PlayerActionType
from app.core.events import Broadcast, Persist
from app.core.records import HandRecordWrite
from app.wire.server import HandShowDown
from tests.builders import act, card, hand_world, player, run

FLOP = (card("Ah"), card("Kd"), card("Qc"))
TURN, RIVER = card("2s"), card("7h")
ACES = (card("Ac"), card("Ad"))
KINGS = (card("Kc"), card("Ks"))
QUEENS = (card("Qd"), card("Qs"))
CHECK = PlayerActionType.CHECK
FOLD = PlayerActionType.FOLD


def _play(world, *moves):
    for nick, move in moves:
        action, amount = (PlayerActionType.BET, move) if isinstance(move, int) else (move, None)
        world, events, err = act(world, origin=nick, action=action, bet_amount=amount)
        assert err is None
    showdowns = [e.msg for e in events if isinstance(e, Broadcast) and isinstance(e.msg, HandShowDown)]
    record, = [e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite)]
    assert len(showdowns) <= 1
    return (showdowns[0] if showdowns else None), {p.seat_position: p.shown for p in record.participants}


def _three_handed(turn=TURN, river=RIVER):
    return hand_world(
        [player("A", 50, seat=1, hole=ACES), player("B", 50, seat=3, hole=KINGS),
         player("C", 50, seat=5, hole=QUEENS)],
        button=5, contributed=dict(A=10, B=10, C=10), flop=FLOP, turn=turn, river=river,
    )


@pytest.mark.parametrize("target, first", [(10, "B"), (30, "C")])
def test_only_last_called_aggressor_and_winner_show(target, first):
    # C 可以跟注或加注，最后跟注的人都不决定亮牌顺序。
    moves = [("A", CHECK), ("B", 10), ("C", target), ("A", target)]
    if target > 10:
        moves.append(("B", target))
    sd, shown = _play(_three_handed(), *moves)
    assert sd.first_to_show == first
    assert [r.nickname for r in sd.reveals] == [first, "A"]
    assert sd.board_winners == ("A",)
    assert shown == {1: "AcAd", 3: "KcKs" if first == "B" else "", 5: "QdQs" if first == "C" else ""}


def test_split_pot_reveals_clockwise_from_river_bettor():
    world = _three_handed(turn=card("Js"), river=card("Th"))
    sd, _ = _play(world, ("A", CHECK), ("B", 10), ("C", 10), ("A", 10))
    assert sd.first_to_show == "B"
    assert [r.nickname for r in sd.reveals] == ["B", "C", "A"]


def test_leaving_bettor_folds_without_forcing_the_caller_to_show():
    world, _, err = act(_three_handed(), origin="A", action=CHECK)
    assert err is None
    for nick in "BC":
        world, _, err = act(world, origin=nick, action=PlayerActionType.BET, bet_amount=10)
        assert err is None
    world, _, err = run(world, LeaveRoom(origin="B"))
    assert err is None
    sd, shown = _play(world, ("A", 10))
    assert sd.first_to_show is None
    assert [r.nickname for r in sd.reveals] == ["A"]
    assert shown == {1: "AcAd", 3: "", 5: ""}


def test_checked_through_skips_empty_and_folded_seats_and_ignores_turn_bet():
    world = hand_world(
        [player("A", 50, seat=5, hole=QUEENS), player("B", 50, seat=1, hole=KINGS),
         player("C", 50, seat=2, hole=(card("3c"), card("4d"))), player("D", 50, seat=3, hole=ACES)],
        status=HandStatus.TURN, button=3, contributed=dict(A=10, B=10, C=10, D=10),
        flop=FLOP, turn=TURN, deck=[RIVER],
    )
    sd, shown = _play(
        world, ("A", CHECK), ("B", CHECK), ("C", CHECK), ("D", 10), ("A", FOLD), ("B", 10), ("C", 10),
        ("B", CHECK), ("C", CHECK), ("D", CHECK),
    )
    assert sd.first_to_show == "B"
    assert [r.nickname for r in sd.reveals] == ["B", "D"]
    assert shown == {5: "", 1: "KcKs", 2: "", 3: "AcAd"}


def _heads_up():
    return hand_world(
        [player("A", 50, seat=0, hole=ACES), player("B", 50, seat=4, hole=KINGS)],
        button=0, acting_position=1, contributed=dict(A=10, B=10), flop=FLOP, turn=TURN, river=RIVER,
    )


def test_heads_up_big_blind_shows_first_when_both_check():
    sd, shown = _play(_heads_up(), ("B", CHECK), ("A", CHECK))
    assert sd.first_to_show == "B"
    assert [r.nickname for r in sd.reveals] == ["B", "A"]
    assert shown == {4: "KcKs", 0: "AcAd"}


def test_losing_caller_showing_one_card_does_not_expose_the_second():
    world, _, err = run(_heads_up(), ShowCards(origin="B", cards=(0,)))
    assert err is None
    sd, shown = _play(world, ("B", CHECK), ("A", 10), ("B", 10))
    assert sd.first_to_show == "A"
    assert [r.nickname for r in sd.reveals] == ["A"]
    assert shown == {4: "Kc??", 0: "AcAd"}


def test_called_all_in_shows_everyone_without_a_first_player():
    sd, shown = _play(_heads_up(), ("B", 50), ("A", 50))
    assert sd.first_to_show is None
    assert {r.nickname for r in sd.reveals} == {"A", "B"}
    assert shown == {4: "KcKs", 0: "AcAd"}


def test_uncalled_river_bet_does_not_force_a_show():
    sd, shown = _play(_heads_up(), ("B", 10), ("A", FOLD))
    assert sd is None
    assert shown == {4: "", 0: ""}
