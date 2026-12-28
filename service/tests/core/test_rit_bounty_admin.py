"""0115:全下后「发两次」、7-2 奖励、管理员加筹码。"""

from datetime import datetime, timezone

from app.core.commands import (
    BustChoice,
    BustExpired,
    ExtendNextHand,
    RabbitHunt,
    GrantChips,
    NextHandDue,
    NextHandVote,
    PlayerAction,
    RitVote,
    SetSevenDeuce,
    SetUserStatus,
    ShowCards,
    StartHand,
    Timeout,
)
from app.core.events import BustTimer, NextHandTimer, Personal as PersonalEv
from app.core.enums import HandStatus, PlayerActionType, PlayerStatus, RoomStatus, UserStatus
from app.core.errors import ErrorCode
from app.core.events import Broadcast, Persist, TurnChanged
from app.core.records import ChipGrantWrite, HandRecordWrite, PointsWrite, ShownCardsWrite
from app.core.reduce import RIT_TIMER_NICK
from app.core.domain import UserState
from app.wire.server import (
    CardsShown,
    ChipsAdded,
    HandStarted,
    RabbitHunted,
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
    assert (sd.board_winners, sd.board_winners2) == (("A",), ("B",))  # 第一块 A 赢,第二块 B 赢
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


# ── 批准加筹码(0117:申请在库里,批准后 shell 投 GrantChips)──
T1 = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)


def _table_with_watcher():
    world = make_table({0: seat("yang", 100, new_here=False), 1: seat("bob", 0, new_here=False)})
    room = world.rooms["r1"]
    room.users_in_room["carol"] = UserStatus.WATCHING
    world.users["carol"] = UserState(uid=9, nickname="carol", points=50, room="r1")
    return world


def _grant(target, amount, *, uid=1, rid=7):
    return GrantChips(origin=None, target=target, target_uid=uid, amount=amount, admin="yang", admin_uid=0, request_id=rid)


def test_grant_puts_chips_on_a_busted_seat():
    world, events, err = run(_table_with_watcher(), _grant("bob", 200))
    assert err is None
    assert world.rooms["r1"].seats[1].points == 200
    added = msgs(events, ChipsAdded)[0]
    assert (added.nickname, added.amount, added.by, added.applied, added.stack) == ("bob", 200, "yang", "seat", 200)
    grant = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, ChipGrantWrite))
    assert (grant.amount, grant.applied, grant.room, grant.grant_key, grant.credit) == (200, "seat", "r1", "req:7", False)


def test_grant_to_a_watcher_goes_to_account():
    world, events, err = run(_table_with_watcher(), _grant("carol", 300, uid=9))
    assert err is None and world.users["carol"].points == 350
    assert any(isinstance(e, Persist) and isinstance(e.payload, PointsWrite) for e in events)
    assert msgs(events, ChipsAdded)[0].applied == "account"


def test_grant_to_someone_not_at_any_table_credits_the_db():
    # 人在大厅 / 离线:world 里没有他 → 只记账,落库时加积分(幂等键 req:<id>)
    world, events, err = run(_table_with_watcher(), _grant("dave", 500, uid=4, rid=12))
    assert err is None
    grant = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, ChipGrantWrite))
    assert (grant.target_uid, grant.amount, grant.credit, grant.grant_key, grant.applied) == (4, 500, True, "req:12", "account")
    assert msgs(events, ChipsAdded) == []


def test_grant_mid_hand_lands_after_the_hand_and_is_not_counted_as_winnings():
    world = hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.RIVER, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world, events, err = run(world, _grant("B", 100))
    assert err is None and msgs(events, ChipsAdded)[0].applied == "after_hand"
    assert world.rooms["r1"].seats[1].points == 0  # 还在手里:先不动
    world, events, err = run(world, PlayerAction(origin="B", action=FOLD))
    assert err is None
    assert world.rooms["r1"].seats[1].points == 150  # 手尾:剩 50 + 加码 100
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert next(p for p in record.participants if p.seat_position == 1).final_points == 50  # 记录不算加码
    assert msgs(events, ChipsAdded)[0].applied == "seat"


# ── 两手之间的倒计时(0117)──
def _ended_with_countdown(delay=15, third=None):
    # A 下注、B 弃 → 手结束;房间开了 15 秒倒计时
    players = [
        player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=TRIP_ACES),
        player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
    ]
    world = hand_world(
        players, button=0, status=HandStatus.RIVER, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world.rooms["r1"].next_hand_delay = delay
    return run(world, PlayerAction(origin="B", action=FOLD))


def _timers(events):
    return [e for e in events if isinstance(e, NextHandTimer)]


def test_hand_end_starts_the_countdown():
    world, events, err = _ended_with_countdown()
    assert err is None
    t = _timers(events)[0]
    assert (t.set_seconds, t.active, t.eligible, t.votes) == (15.0, True, ("A", "B"), ())
    assert world.rooms["r1"].next_hand is not None


def test_no_countdown_when_disabled():
    world, events, _ = _ended_with_countdown(delay=0)
    assert _timers(events) == [] and world.rooms["r1"].next_hand is None


def test_everyone_votes_next_hand_starts_now():
    world, _, _ = _ended_with_countdown()
    world, events, err = run(world, NextHandVote(origin="A", started_at=T1))
    assert err is None and _timers(events)[0].votes == ("A",)
    assert world.rooms["r1"].hand is None  # 还差 B
    world, events, err = run(world, NextHandVote(origin="B", started_at=T1))
    assert err is None
    assert msgs(events, HandStarted) and world.rooms["r1"].hand is not None
    assert world.rooms["r1"].hand.start_time == T1
    assert world.rooms["r1"].next_hand is None


def test_countdown_runs_out_and_deals_everyone_in():
    world, _, _ = _ended_with_countdown()
    token = world.rooms["r1"].next_hand.token
    world, events, err = run(world, NextHandDue(origin=None, room="r1", token=token, started_at=T1))
    assert err is None and msgs(events, HandStarted)
    assert {p.nickname for p in world.rooms["r1"].hand.players} == {"A", "B"}
    # 过期的到点(同一 token 再来一次)什么都不做
    _, events, err = run(world, NextHandDue(origin=None, room="r1", token=token, started_at=T1))
    assert err is None and events == []


def test_extend_adds_time_and_start_button_counts_as_a_vote():
    world, _, _ = _ended_with_countdown()
    world, events, err = run(world, ExtendNextHand(origin="B"))
    assert err is None and _timers(events)[0].add_seconds == 10
    world, _, _ = run(world, SetUserStatus(origin="A", status=UserStatus.READY_TO_PLAY, seat=0))
    world, events, err = run(world, StartHand(origin="A", seat=0, started_at=T1))
    assert err is None and world.rooms["r1"].hand is None  # 倒计时里点 Start = 点了下一手,还在等 B
    assert _timers(events)[0].votes == ("A",)


def test_auto_next_switch_turns_the_countdown_off_and_on():
    from app.core.commands import SetAutoNext

    world, _, _ = _ended_with_countdown()
    world.rooms["r1"].next_hand_default = 15
    world, events, err = run(world, SetAutoNext(origin="A", enabled=False))
    assert err is None and world.rooms["r1"].next_hand is None and world.rooms["r1"].next_hand_delay == 0
    assert _timers(events)[0].active is False
    assert [m.auto_next for m in msgs(events, type(events[0].msg))] == [False]
    world, events, err = run(world, SetAutoNext(origin="A", enabled=True))
    assert err is None and world.rooms["r1"].next_hand_delay == 15


def test_sitting_out_leaves_one_player_so_the_countdown_stops():
    world, _, _ = _ended_with_countdown()
    world, events, err = run(world, SetUserStatus(origin="B", status=UserStatus.SITTING_OUT, seat=1))
    assert err is None
    assert _timers(events)[0].active is False and world.rooms["r1"].next_hand is None
    # 回来 → 又够两个人:重新倒计时
    world, events, err = run(world, SetUserStatus(origin="B", status=UserStatus.SITTING_IN, seat=1))
    assert err is None and _timers(events)[0].set_seconds == 15.0


def test_busted_player_getting_chips_starts_the_countdown():
    # A 赢光 B:手尾只剩 A 有筹码 → 不倒计时;批了 B 的筹码 → 够两个人,开始倒计时
    world = hand_world(
        [
            player("A", 0, seat=0, status=PlayerStatus.ALLIN, bet_amount=50, has_acted=True, hole=TRIP_ACES),
            player("B", 0, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.RIVER, last_bet=50, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world.rooms["r1"].hand.players[1].points = 50
    world.rooms["r1"].next_hand_delay = 15
    world, events, err = run(world, PlayerAction(origin="B", action=BET, bet_amount=50))
    assert err is None and world.rooms["r1"].seats[1].points == 0 and _timers(events) == []
    world, events, err = run(world, _grant("B", 100))
    assert err is None and _timers(events)[0].set_seconds == 15.0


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


def test_heads_up_player_can_show_one_card_mid_hand():
    world = _river_showdown()
    world, events, err = run(world, ShowCards(origin="B", cards=(0,)))
    assert err is None
    shown = msgs(events, CardsShown)[0]
    assert (shown.nickname, shown.left, shown.right) == ("B", card("Kc"), None)
    # 亮了就算:B 输了也照样留着这张(结算记录里 ??)
    world, events, _ = run(world, PlayerAction(origin="B", action=BET, bet_amount=10))
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert next(p for p in record.participants if p.seat_position == 1).shown == "Kc??"


def test_mid_hand_show_is_one_card_and_can_be_taken_back():
    world = _river_showdown()
    _, _, err = run(world, ShowCards(origin="B", cards=(0, 1)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW  # 单挑中途只能亮一张
    world, _, _ = run(world, ShowCards(origin="B", cards=(0,)))
    world, events, err = run(world, ShowCards(origin="B", cards=()))  # 收回
    assert err is None
    shown = msgs(events, CardsShown)[0]
    assert (shown.left, shown.right) == (None, None)
    _, _, err = run(world, ShowCards(origin="B", cards=(1,)))  # 收回后不能换另一张
    assert err.code is ErrorCode.NOTHING_TO_SHOW
    world, events, err = run(world, ShowCards(origin="B", cards=(0,)))  # 同一张可以再亮
    assert err is None and msgs(events, CardsShown)[0].left == card("Kc")
    world, events, _ = run(world, PlayerAction(origin="B", action=FOLD))
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert next(p for p in record.participants if p.seat_position == 1).shown == "Kc??"


def test_cannot_show_after_sitting_out_or_standing_up():
    world, _, _ = run(_river_showdown(), PlayerAction(origin="B", action=BET, bet_amount=10))
    world.rooms["r1"].next_hand_delay = 0
    w2, _, err = run(world, SetUserStatus(origin="B", status=UserStatus.SITTING_OUT, seat=1))
    assert err is None
    _, _, err = run(w2, ShowCards(origin="B", cards=(0,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW
    w3, _, err = run(world, SetUserStatus(origin="B", status=UserStatus.WATCHING, seat=1))
    assert err is None
    _, _, err = run(w3, ShowCards(origin="B", cards=(0,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW


def test_no_mid_hand_show_with_three_players_left():
    world = _three_handed(False, (card("7c"), card("2d")))
    world.rooms["r1"].hand.players[2].status = PlayerStatus.ACTIVE  # 三人都还在
    _, _, err = run(world, ShowCards(origin="A", cards=(0,)))
    assert err.code is ErrorCode.NOTHING_TO_SHOW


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


# ── 兔子牌(0118)──
def test_rabbit_hunt_after_everyone_folds_on_the_flop():
    # flop 上 B 弃 → 这手结束,turn / river 没发;兔子牌就是牌堆接下来那两张
    world = hand_world(
        [
            player("A", 40, seat=0, bet_amount=10, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.FLOP, last_bet=10, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, deck=[TURN, RIVER, card("3d")],
    )
    world, events, err = run(world, PlayerAction(origin="B", action=FOLD))
    assert err is None
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    world, events, err = run(world, RabbitHunt(origin="B"))
    assert err is None
    r = msgs(events, RabbitHunted)[0]
    assert (r.nickname, r.board, r.cards) == ("B", FLOP, (TURN, RIVER))
    assert not any(isinstance(e, Persist) for e in events)  # 只看,不记
    assert record.board == "".join(c.to_treys() for c in FLOP)  # 手牌记录里的公共牌不变
    _, events, err = run(world, RabbitHunt(origin="A"))  # 已经亮过:不重复
    assert err is None and events == []


def test_no_rabbit_when_the_board_ran_out():
    world, _, _ = run(_river_showdown(), PlayerAction(origin="B", action=BET, bet_amount=10))
    _, _, err = run(world, RabbitHunt(origin="A"))
    assert err.code is ErrorCode.NO_RABBIT


# ── 输光了(0125)──
def _b_busts():
    # A 全下 50 赢 → B 跟光 0 筹码
    world = hand_world(
        [
            player("A", 0, seat=0, status=PlayerStatus.ALLIN, bet_amount=50, has_acted=True, hole=TRIP_ACES),
            player("B", 50, seat=1, bet_amount=0, has_acted=False, hole=TRIP_KINGS),
        ],
        button=0, status=HandStatus.RIVER, last_bet=50, acting_position=1,
        contributed={"A": 10, "B": 10}, flop=FLOP, turn=TURN, river=RIVER,
    )
    world, events, err = run(world, PlayerAction(origin="B", action=BET, bet_amount=50))
    assert err is None and world.rooms["r1"].seats[1].points == 0
    return world, events


def test_busted_player_is_asked_and_timer_starts():
    world, events = _b_busts()
    prompt = [e for e in events if isinstance(e, PersonalEv) and e.msg.type == "busted_prompt"]
    assert [(p.nick, p.msg.seconds) for p in prompt] == [("B", 60)]
    t = [e for e in events if isinstance(e, BustTimer)][0]
    assert (t.nick, t.seconds) == ("B", 60) and world.rooms["r1"].busted == {"B": t.token}


def test_no_choice_means_spectating():
    world, events = _b_busts()
    token = world.rooms["r1"].busted["B"]
    world, events, err = run(world, BustExpired(origin=None, room="r1", nick="B", token=token))
    assert err is None
    assert world.rooms["r1"].seats[1] is None and world.rooms["r1"].users_in_room["B"] is UserStatus.WATCHING
    assert world.rooms["r1"].busted == {}


def test_getting_chips_cancels_the_timer():
    world, _ = _b_busts()
    token = world.rooms["r1"].busted["B"]
    world, _, err = run(world, _grant("B", 100))
    assert err is None and world.rooms["r1"].busted == {}
    world, events, err = run(world, BustExpired(origin=None, room="r1", nick="B", token=token))
    assert err is None and events == [] and world.rooms["r1"].seats[1].points == 100


def test_choosing_add_gives_three_minutes_and_watch_stands_up_now():
    world, _ = _b_busts()
    old = world.rooms["r1"].busted["B"]
    world, events, err = run(world, BustChoice(origin="B", choice="add"))
    assert err is None and [e.seconds for e in events if isinstance(e, BustTimer)] == [180]
    world, events, _ = run(world, BustExpired(origin=None, room="r1", nick="B", token=old))  # 旧计时不算
    assert events == [] and world.rooms["r1"].seats[1] is not None
    world, events, err = run(world, BustChoice(origin="B", choice="watch"))
    assert err is None and world.rooms["r1"].seats[1] is None


# ── 表情(0126)──
def test_seated_player_emote_is_broadcast():
    from app.core.commands import SendEmote
    from app.wire.server import EmoteShown

    world, events, err = run(_table_with_watcher(), SendEmote(origin="yang", emote="angry"))
    assert err is None
    shown = msgs(events, EmoteShown)
    assert [(m.nickname, m.emote) for m in shown] == [("yang", "angry")]


def test_watcher_cannot_emote():
    from app.core.commands import SendEmote

    _, events, err = run(_table_with_watcher(), SendEmote(origin="carol", emote="angry"))
    assert err is not None and err.code == ErrorCode.NOT_YOUR_SEAT and events == []


# ── 买入限制(0128)──
def _limited_table(stack):
    from app.core.domain import UserState as _US

    world = make_table({0: seat("yang", stack, new_here=False), 1: seat("bob", 100, new_here=False)})
    room = world.rooms["r1"]
    room.buy_in_min, room.buy_in_max = 2000, 10000
    world.users["yang"] = _US(uid=0, nickname="yang", points=50000, room="r1")
    return world


def test_buy_in_to_empty_seat_must_be_within_limits():
    from app.core.commands import BuyIn

    for bad in (1999, 10001):
        _, events, err = run(_limited_table(0), BuyIn(origin="yang", seat=0, amount=bad))
        assert err is not None and err.code == ErrorCode.INVALID_BUY_IN and events == []
    for ok in (2000, 10000):
        world, _, err = run(_limited_table(0), BuyIn(origin="yang", seat=0, amount=ok))
        assert err is None and world.rooms["r1"].seats[0].points == ok


def test_top_up_cannot_take_the_stack_over_the_max():
    from app.core.commands import BuyIn

    _, _, err = run(_limited_table(9000), BuyIn(origin="yang", seat=0, amount=1001))
    assert err is not None and err.code == ErrorCode.INVALID_BUY_IN
    world, _, err = run(_limited_table(9000), BuyIn(origin="yang", seat=0, amount=1000))
    assert err is None and world.rooms["r1"].seats[0].points == 10000
    # 补码可以少于下限(只要补完不超过上限)
    world, _, err = run(_limited_table(500), BuyIn(origin="yang", seat=0, amount=100))
    assert err is None and world.rooms["r1"].seats[0].points == 600


# ── 买入限制可以在房间设置里改(0128)──
def test_anyone_seated_can_change_buy_in_limits_and_default_is_clamped():
    from app.core.commands import SetBuyInLimits
    from app.wire.server import RoomConfigChanged

    world = _limited_table(0)
    world.rooms["r1"].buy_in = 2000
    world, events, err = run(world, SetBuyInLimits(origin="bob", buy_in_min=4000, buy_in_max=20000))
    assert err is None
    room = world.rooms["r1"]
    assert (room.buy_in_min, room.buy_in_max, room.buy_in) == (4000, 20000, 4000)
    cfg = msgs(events, RoomConfigChanged)[0]
    assert (cfg.buy_in_min, cfg.buy_in_max, cfg.buy_in) == (4000, 20000, 4000)
    # 新限制马上生效
    from app.core.commands import BuyIn

    _, _, err = run(world, BuyIn(origin="yang", seat=0, amount=3000))
    assert err is not None and err.code == ErrorCode.INVALID_BUY_IN
    world2, _, err = run(world, BuyIn(origin="yang", seat=0, amount=15000))
    assert err is None and world2.rooms["r1"].seats[0].points == 15000


def test_default_buy_in_must_sit_inside_the_limits():
    from app.core.commands import SetBuyIn

    _, _, err = run(_limited_table(0), SetBuyIn(origin="yang", amount=12000))
    assert err is not None and err.code == ErrorCode.INVALID_BUY_IN
    world, _, err = run(_limited_table(0), SetBuyIn(origin="yang", amount=6000))
    assert err is None and world.rooms["r1"].buy_in == 6000


def test_buy_in_limits_cannot_change_mid_hand():
    from app.core.commands import SetBuyInLimits

    world = hand_world(
        [player("A", 100, seat=0), player("B", 100, seat=1)],
        button=0, status=HandStatus.PRE_FLOP, last_bet=2, acting_position=0,
    )
    _, _, err = run(world, SetBuyInLimits(origin="A", buy_in_min=10, buy_in_max=20))
    assert err is not None and err.code == ErrorCode.HAND_IN_PROGRESS
