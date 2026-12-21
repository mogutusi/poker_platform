"""0115:全下后「发两次」、7-2 奖励、管理员加筹码。"""

from app.core.commands import (
    CancelChipRequest,
    LeaveRoom,
    PlayerAction,
    RequestChips,
    ResolveChipRequest,
    RitVote,
    SetSevenDeuce,
    ShowCards,
    Timeout,
)
from app.core.enums import HandStatus, PlayerActionType, PlayerStatus, RoomStatus, UserStatus
from app.core.errors import ErrorCode
from app.core.events import Broadcast, Persist, TurnChanged
from app.core.records import ChipGrantWrite, HandRecordWrite, PointsWrite, ShownCardsWrite
from app.core.reduce import RIT_TIMER_NICK
from app.core.domain import UserState
from app.wire.server import (
    CardsShown,
    ChipRequestClosed,
    ChipRequestOpened,
    ChipsAdded,
    HandEnded,
    HandShowDown,
    RitOffered,
    RitResolved,
    SevenDeuceBounty,
)
from tests.builders import card, hand_world, make_table, player, run, seat

BET = PlayerActionType.BET
FOLD = PlayerActionType.FOLD
FLOP = (card("Ah"), card("Kd"), card("Qc"))
TURN, RIVER = card("2s"), card("7h")  # 第一块:A♥ K♦ Q♣ 2♠ 7♥ → 三条 A 赢
TURN2, RIVER2 = card("Kh"), card("3d")  # 第二块:A♥ K♦ Q♣ K♥ 3♦ → K 四条赢
TRIP_ACES = (card("Ac"), card("Ad"))
TRIP_KINGS = (card("Kc"), card("Ks"))


def msgs(events, kind):
    return [e.msg for e in events if isinstance(e, Broadcast) and isinstance(e.msg, kind)]


def allin_on_flop():
    # flop 上 A 已 all-in 50,B 跟成 all-in;各已投 10 → 总底池 120
    world = hand_world(
        [
            player("A", 0, seat=0, status=PlayerStatus.ALLIN, bet_amount=50, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.FLOP, last_bet=50, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, deck=[TURN, RIVER, TURN2, RIVER2],
    )
    world, events, err = run(world, PlayerAction(origin="B", action=BET, bet_amount=50))
    assert err is None
    return world, events


# ── 发两次 ──
def test_allin_offers_rit_and_arms_a_short_timer():
    world, events = allin_on_flop()
    offer = msgs(events, RitOffered)[0]
    assert set(offer.players) == {"A", "B"} and offer.timeout_s == 12
    timer = next(e for e in events if isinstance(e, TurnChanged))
    assert timer.acting_nick == RIT_TIMER_NICK and timer.timeout_s == 12
    hand = world.rooms["r1"].hand
    assert hand is not None and hand.rit_pending == {"A", "B"} and hand.acting_position is None


def test_both_agree_runs_twice_and_splits_the_pot():
    world, _ = allin_on_flop()
    world, events, err = run(world, RitVote(origin="A", agree=True))
    assert err is None and world.rooms["r1"].hand is not None  # 只一人同意,还在等
    world, events, err = run(world, RitVote(origin="B", agree=True))
    assert err is None
    assert msgs(events, RitResolved)[0].twice is True
    sd = msgs(events, HandShowDown)[0]
    assert sd.board == (*FLOP, TURN, RIVER)
    assert sd.second_board == (*FLOP, TURN2, RIVER2)  # 第二块只补发 turn/river,flop 共用
    names = {r.nickname: (r.hand_name, r.hand_name2) for r in sd.reveals}
    assert names["A"] == ("Three of a kind, Aces", "Aces full of Kings")
    assert names["B"] == ("Three of a kind, Kings", "Four of a kind, Kings")
    room = world.rooms["r1"]
    assert room.hand is None
    assert room.seats[0].points == 60 and room.seats[1].points == 60  # 各赢一块,各拿一半
    ended = msgs(events, HandEnded)[0]
    assert {w.nickname: w.amount for w in ended.winnings} == {"A": 60, "B": 60}


def test_one_no_runs_once_immediately():
    world, _ = allin_on_flop()
    world, events, err = run(world, RitVote(origin="B", agree=False))
    assert err is None
    assert msgs(events, RitResolved)[0].twice is False
    assert msgs(events, HandShowDown)[0].second_board == ()
    assert world.rooms["r1"].seats[0].points == 120  # 只发一次,三条 A 全拿


def test_timer_expiry_runs_once():
    world, events = allin_on_flop()
    world, _, _ = run(world, RitVote(origin="A", agree=True))
    hand = world.rooms["r1"].hand
    world, events, err = run(world, Timeout(origin=None, nick=RIT_TIMER_NICK, room="r1", hand_seq=hand.seq, epoch=hand.epoch))
    assert err is None
    assert msgs(events, RitResolved)[0].twice is False and world.rooms["r1"].hand is None


def test_cannot_vote_when_not_asked():
    world, _ = allin_on_flop()
    world.rooms["r1"].hand.rit_pending.discard("B")  # B 不在要表态的人里
    _, _, err = run(world, RitVote(origin="B", agree=True))
    assert err is not None and err.code is ErrorCode.NO_RIT_VOTE


def test_odd_pot_extra_chip_goes_to_first_run():
    world = hand_world(
        [
            player("A", 0, seat=0, status=PlayerStatus.ALLIN, bet_amount=51, has_acted=True, hole=TRIP_ACES),
            player("B", 51, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.FLOP, last_bet=51, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, deck=[TURN, RIVER, TURN2, RIVER2],
    )
    world, _, _ = run(world, PlayerAction(origin="B", action=BET, bet_amount=51))
    world, _, _ = run(world, RitVote(origin="A", agree=True))
    world, _, _ = run(world, RitVote(origin="B", agree=True))
    room = world.rooms["r1"]
    assert room.seats[0].points == 62 and room.seats[1].points == 60  # 122 = 62 + 60,守恒
    assert room.seats[0].points + room.seats[1].points == 122


# ── 7-2 奖励 ──
def _three_handed(seven_deuce: bool, winner_hole, *, b_points=50, c_points=50):
    world = hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=winner_hole),
            player("B", b_points, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
            player("C", c_points, seat=2, status=PlayerStatus.FOLDED, hole=(card("9c"), card("9d"))),
        ],
        button=0, status=HandStatus.RIVER, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10, "C": 4}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world.rooms["r1"].seven_deuce = seven_deuce
    return world


def test_seven_deuce_bounty_paid_by_everyone_dealt_in():
    world = _three_handed(True, (card("7c"), card("2d")))
    world, events, err = run(world, PlayerAction(origin="B", action=FOLD))  # B 弃 → A 拿 7-2 无摊牌赢下
    assert err is None
    bounty = msgs(events, SevenDeuceBounty)[0]
    assert bounty.nickname == "A" and bounty.per_player == 4  # 2 个大盲(小盲 1)
    assert {p.nickname: p.amount for p in bounty.payers} == {"B": 4, "C": 4}  # 弃了牌的也要付
    assert {c.rank.value for c in bounty.hole_cards} == {"7", "2"}  # 领奖要亮牌
    room = world.rooms["r1"]
    # A:剩 40 + 底池 34 + 奖励 8 = 82;B:50 - 4;C:50 - 4
    assert (room.seats[0].points, room.seats[1].points, room.seats[2].points) == (82, 46, 46)
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    a = next(p for p in record.participants if p.seat_position == 0)
    assert a.shown == "7c2d" and not a.showed  # 历史里能看到他的 7-2;没打到摊牌,统计不算摊牌


def test_no_bounty_when_off_or_not_seven_deuce():
    for world in (_three_handed(False, (card("7c"), card("2d"))), _three_handed(True, (card("7c"), card("3d")))):
        _, events, _ = run(world, PlayerAction(origin="B", action=FOLD))
        assert msgs(events, SevenDeuceBounty) == []


def test_bounty_capped_at_what_the_payer_has():
    world = _three_handed(True, (card("7h"), card("2h")), c_points=1)
    world, events, _ = run(world, PlayerAction(origin="B", action=FOLD))
    assert {p.nickname: p.amount for p in msgs(events, SevenDeuceBounty)[0].payers} == {"B": 4, "C": 1}


def test_seven_deuce_toggle_is_a_room_setting():
    world = make_table({0: seat("A", 100, new_here=False), 1: seat("B", 100, new_here=False)})
    world, events, err = run(world, SetSevenDeuce(origin="A", enabled=True))
    assert err is None and world.rooms["r1"].seven_deuce is True
    assert msgs(events, type(events[0].msg))[0].seven_deuce is True  # RoomConfigChanged 带上它


# ── 加筹码申请(0116)──
def _table_with_watcher():
    world = make_table({0: seat("yang", 100, new_here=False), 1: seat("bob", 0, new_here=False)})
    room = world.rooms["r1"]
    room.users_in_room["carol"] = UserStatus.WATCHING
    world.users["carol"] = UserState(uid=9, nickname="carol", points=50, room="r1")
    return world


def _request(world, nick, amount):
    world, events, err = run(world, RequestChips(origin=nick, amount=amount))
    assert err is None
    opened = msgs(events, ChipRequestOpened)[0]
    assert (opened.nickname, opened.amount) == (nick, amount)
    return world, opened.id


def test_request_then_approve_puts_chips_on_a_busted_seat():
    world, rid = _request(_table_with_watcher(), "bob", 200)
    assert world.rooms["r1"].seats[1].points == 0  # 申请本身不加
    world, events, err = run(world, ResolveChipRequest(origin="yang", request_id=rid, approve=True))
    assert err is None
    closed = msgs(events, ChipRequestClosed)[0]
    assert (closed.outcome, closed.by) == ("approved", "yang")
    assert world.rooms["r1"].seats[1].points == 200
    added = msgs(events, ChipsAdded)[0]
    assert (added.nickname, added.amount, added.by, added.applied, added.stack) == ("bob", 200, "yang", "seat", 200)
    grant = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, ChipGrantWrite))
    assert (grant.amount, grant.applied, grant.room) == (200, "seat", "r1")
    assert world.rooms["r1"].chip_requests == {}


def test_reject_adds_nothing():
    world, rid = _request(_table_with_watcher(), "bob", 200)
    world, events, err = run(world, ResolveChipRequest(origin="yang", request_id=rid, approve=False))
    assert err is None and msgs(events, ChipRequestClosed)[0].outcome == "rejected"
    assert msgs(events, ChipsAdded) == [] and world.rooms["r1"].seats[1].points == 0
    assert not any(isinstance(e, Persist) for e in events)
    _, _, err = run(world, ResolveChipRequest(origin="yang", request_id=rid, approve=True))  # 处理过就没了
    assert err.code is ErrorCode.NO_SUCH_REQUEST


def test_one_request_at_a_time_and_cancel():
    world, rid = _request(_table_with_watcher(), "bob", 200)
    _, _, err = run(world, RequestChips(origin="bob", amount=100))
    assert err.code is ErrorCode.CHIP_REQUEST_PENDING
    world, events, err = run(world, CancelChipRequest(origin="bob"))
    assert err is None and msgs(events, ChipRequestClosed)[0].outcome == "cancelled"
    world, _ = _request(world, "bob", 100)  # 撤了可以重新申请


def test_watcher_request_goes_to_account():
    world, rid = _request(_table_with_watcher(), "carol", 300)
    world, events, err = run(world, ResolveChipRequest(origin="yang", request_id=rid, approve=True))
    assert err is None and world.users["carol"].points == 350
    assert any(isinstance(e, Persist) and isinstance(e.payload, PointsWrite) for e in events)
    assert msgs(events, ChipsAdded)[0].applied == "account"


def test_leaving_cancels_the_request_and_snapshot_lists_open_ones():
    world, _ = _request(_table_with_watcher(), "carol", 300)
    world, _ = _request(world, "bob", 50)
    from app.core.reduce import _state_snapshot

    snap = _state_snapshot(world.rooms["r1"], "r1", for_nick="yang")
    assert [(r.nickname, r.amount) for r in snap.chip_requests] == [("carol", 300), ("bob", 50)]
    world, events, err = run(world, LeaveRoom(origin="carol"))
    assert err is None
    assert [(c.nickname, c.outcome) for c in msgs(events, ChipRequestClosed)] == [("carol", "cancelled")]
    assert [r.nickname for r in world.rooms["r1"].chip_requests.values()] == ["bob"]


def test_approve_mid_hand_lands_after_the_hand_and_is_not_counted_as_winnings():
    world = hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.RIVER, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world, rid = _request(world, "B", 100)
    world, events, err = run(world, ResolveChipRequest(origin="A", request_id=rid, approve=True))
    assert err is None and msgs(events, ChipsAdded)[0].applied == "after_hand"
    assert world.rooms["r1"].seats[1].points == 0  # 还在手里:先不动
    world, events, err = run(world, PlayerAction(origin="B", action=FOLD))
    assert err is None
    assert world.rooms["r1"].seats[1].points == 150  # 手尾:剩 50 + 加码 100
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert next(p for p in record.participants if p.seat_position == 1).final_points == 50  # 记录不算加码
    assert msgs(events, ChipsAdded)[0].applied == "seat"


def test_bad_amount_rejected_in_core_too():
    _, _, err = run(_table_with_watcher(), RequestChips(origin="bob", amount=0))
    assert err.code is ErrorCode.INVALID_AMOUNT


# ── 亮牌 / 盖牌(0116)──
def _river_showdown(*, all_in=False):
    # A 下注 10,B 跟 → 摊牌:A 三条 A 赢,B 三条 K 输
    b_status = PlayerStatus.ALLIN if all_in else PlayerStatus.ACTIVE
    return hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS, status=b_status),
        ],
        button=0, status=HandStatus.RIVER, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )


def test_showdown_shows_the_winner_and_mucks_the_loser():
    world, events, err = run(_river_showdown(), PlayerAction(origin="B", action=BET, bet_amount=10))
    assert err is None
    sd = msgs(events, HandShowDown)[0]
    assert [r.nickname for r in sd.reveals] == ["A"]  # 输家 B 自动盖牌
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    parts = {p.seat_position: p for p in record.participants}
    assert parts[0].shown == "AcAd" and parts[1].shown == ""
    assert parts[0].showed and parts[1].showed  # 两人都打到了摊牌(统计照旧)


def test_loser_can_show_one_card_then_the_other():
    world, _, _ = run(_river_showdown(), PlayerAction(origin="B", action=BET, bet_amount=10))
    world, events, err = run(world, ShowCards(origin="B", cards=(1,)))
    assert err is None
    shown = msgs(events, CardsShown)[0]
    assert (shown.nickname, shown.left, shown.right) == ("B", None, card("Ks"))
    w = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, ShownCardsWrite))
    assert w.cards == "??Ks" and w.record_key.startswith("r1:1@")
    world, events, err = run(world, ShowCards(origin="B", cards=(0,)))
    shown = msgs(events, CardsShown)[0]
    assert (shown.left, shown.right) == (card("Kc"), card("Ks"))
    _, events, err = run(world, ShowCards(origin="B", cards=(0, 1)))  # 全亮过了:幂等
    assert err is None and events == []


def test_winner_without_showdown_can_show():
    world = _three_handed(False, (card("7c"), card("2d")))
    world, _, _ = run(world, PlayerAction(origin="B", action=FOLD))
    world, events, err = run(world, ShowCards(origin="A", cards=(0, 1)))
    assert err is None and msgs(events, CardsShown)[0].left == card("7c")
    world, events, err = run(world, ShowCards(origin="C", cards=(0,)))  # 弃了牌的也能亮
    assert err is None


def test_all_in_showdown_shows_everyone():
    # A 已经全下,B 跟 → 有人全下:两家的牌都翻开
    world = _river_showdown(all_in=False)
    world.rooms["r1"].hand.players[0].status = PlayerStatus.ALLIN
    world.rooms["r1"].hand.players[0].points = 0
    world, events, err = run(world, PlayerAction(origin="B", action=BET, bet_amount=10))
    assert err is None
    assert sorted(r.nickname for r in msgs(events, HandShowDown)[0].reveals) == ["A", "B"]


def test_cannot_show_when_not_dealt_in_or_once_next_hand_starts():
    world, _, _ = run(_river_showdown(), PlayerAction(origin="B", action=BET, bet_amount=10))
    world.rooms["r1"].users_in_room["zed"] = UserStatus.WATCHING
    world.users["zed"] = UserState(uid=7, nickname="zed", points=0, room="r1")
    _, _, err = run(world, ShowCards(origin="zed", cards=(0,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW
    _, _, err = run(world, ShowCards(origin="B", cards=(2,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW
    world.rooms["r1"].last_hand = None  # 新一手开始时清掉(见 _start_hand)
    _, _, err = run(world, ShowCards(origin="B", cards=(0,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW


def test_rit_timer_routes_to_its_room_through_checkout():
    # 计时器的 nick 不是玩家:shell 的 checkout 须按 cmd.room 找房,否则这条超时永远落空(0115)
    from app.shell.world import checkout

    world, _ = allin_on_flop()
    hand = world.rooms["r1"].hand
    cmd = Timeout(origin=None, nick=RIT_TIMER_NICK, room="r1", hand_seq=hand.seq, epoch=hand.epoch)
    assert checkout(world, cmd).room_name == "r1"
