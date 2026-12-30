"""发两次从真实盲注和全下行动开始，核对两块牌的分池、退款和 7-2 奖励。"""

import pytest

from app.core.commands import RitVote, StartHand
from app.core.enums import PlayerActionType
from app.core.events import Broadcast, Persist
from app.core.records import HandRecordWrite
from app.wire.server import HandEnded, HandShowDown, RitOffered, SevenDeuceBounty
from tests.builders import T0, act, card, deck_for, make_table, run, seat


def _play_twice(*, c_stack=102, folded_raises=False, bounty=False):
    # 座位顺序从小盲 A 到庄家 C。D、E 如在座，先加注再弃牌。
    stacks = {"A": 101, "B": 102}
    if folded_raises:
        stacks.update(D=200, E=200)
    stacks["C"] = c_stack
    world = make_table(
        {i: seat(n, chips, new_here=False) for i, (n, chips) in enumerate(stacks.items())},
        button=len(stacks) - 2, small_blind=10,
    )
    world.rooms["r1"].seven_deuce = bounty
    holes = {"A": "AcAd", "B": "7d2c", "C": "3h3s", "D": "9c9d", "E": "4c4d"}
    # 第一块 A 三条 > B 一对 7 > C 一对 3。第二块 C 四条赢两个池。
    deck = deck_for(
        [(card(holes[n][:2]), card(holes[n][2:])) for n in stacks],
        [card(c) for c in "As Kd Qh 7c 6h 3c 3d 5s 8h Ts".split()],
    )
    world, _, err = run(world, StartHand(origin="A", seat=0, started_at=T0, deck=deck))
    assert err is None
    actions = [("D", 41), ("E", 62)] if folded_raises else []
    actions += [("C", c_stack), ("A", 101), ("B", 102)]
    if folded_raises:
        actions += [("D", None), ("E", None)]
    for nick, amount in actions:
        action = PlayerActionType.FOLD if amount is None else PlayerActionType.BET
        world, events, err = act(world, origin=nick, action=action, bet_amount=amount)
        assert err is None
    offered, = [e.msg for e in events if isinstance(e, Broadcast) and isinstance(e.msg, RitOffered)]
    assert set(offered.players) == {"A", "B", "C"}
    for nick in offered.players:
        world, events, err = run(world, RitVote(origin=nick, agree=True))
        assert err is None
    messages = [e.msg for e in events if isinstance(e, Broadcast)]
    showdown, = [m for m in messages if isinstance(m, HandShowDown)]
    assert (showdown.board_winners, showdown.board_winners2) == (("A",), ("C",))
    ended, = [m for m in messages if isinstance(m, HandEnded)]
    record, = [e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite)]
    assert record.final_pot == sum(w.amount for w in ended.winnings)
    assert sum(s.points for s in ended.stacks) == sum(stacks.values())
    assert {p.seat_position: p.final_points for p in record.participants} == {
        s.seat_position: s.points for s in ended.stacks
    }
    return ended, [m for m in messages if isinstance(m, SevenDeuceBounty)]


@pytest.mark.parametrize("c_stack", [102, 201])
def test_each_board_gets_half_the_side_pot_after_uncalled_chips_returned(c_stack):
    ended, _ = _play_twice(c_stack=c_stack)
    # 主池 303 分为 152/151，B、C 的边池 2 分为 1/1。C 单独多投的部分全退。
    assert {p.nickname: p.amount for p in ended.refunds} == ({"C": 99} if c_stack == 201 else {})
    assert {p.nickname: p.amount for p in ended.winnings} == {"A": 152, "B": 1, "C": 152}


def test_folded_raises_do_not_split_one_main_pot_into_extra_rounding_steps():
    ended, _ = _play_twice(folded_raises=True)
    # 弃牌的 41 和 62 全计入主池 406，两块各 203。若按 205/84/117 三档取整就会偏一枚。
    assert not ended.refunds
    assert {p.nickname: p.amount for p in ended.winnings} == {"A": 203, "B": 1, "C": 204}
    assert {s.nickname: s.points for s in ended.stacks} == {"A": 203, "B": 1, "C": 204, "D": 159, "E": 138}


def test_first_board_one_chip_side_pot_win_triggers_seven_deuce_bounty():
    ended, bounties = _play_twice(bounty=True)
    bounty, = bounties
    assert bounty.nickname == "B" and bounty.total == 80
    assert {p.nickname: p.amount for p in bounty.payers} == {"A": 40, "C": 40}
    assert {s.nickname: s.points for s in ended.stacks} == {"A": 112, "B": 81, "C": 112}
