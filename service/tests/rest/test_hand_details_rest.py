"""/hands 的牌面明细与隐私边界 + 余额榜隐私与离线统计。"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.pool import StaticPool

from app.auth.session import SessionStore
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import HandDetail, HandParticipant, HandParticipantDetail, HandRecord, User
from app.db.queries import StatsRow, public_second_board
from app.rest.hands import make_hands_router
from app.rest.leaderboard import compute_stats, make_leaderboard_router
from tests.rest._sealed import T0, TTL, call

_T = datetime(2026, 1, 1, tzinfo=timezone.utc)


async def _seeded():
    # hand1:alice 赢 bob,bob 弃牌,没摊牌。hand2:bob 与 carol 摊牌(alice 没参与)。
    engine = make_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    await create_all(engine)
    sm = make_sessionmaker(engine)
    async with sm() as s:
        async with s.begin():
            s.add_all([User(id=1, nickname="alice", points=100), User(id=2, nickname="bob", points=200),
                       User(id=3, nickname="carol", points=300)])
            s.add_all([
                HandRecord(id=1, dedupe_key="r1:1", room="r1", start_time=_T, end_time=_T, final_pot=20),
                HandRecord(id=2, dedupe_key="r1:2", room="r1", start_time=_T, end_time=_T, final_pot=40),
            ])
            await s.flush()
            s.add_all([
                HandParticipant(hand_id=1, uid=1, initial_points=10, final_points=20),
                HandParticipant(hand_id=1, uid=2, initial_points=10, final_points=0),
                HandParticipant(hand_id=2, uid=2, initial_points=20, final_points=40),
                HandParticipant(hand_id=2, uid=3, initial_points=20, final_points=0),
                HandDetail(hand_id=1, board="", button_position=0, big_blind=2),
                HandDetail(hand_id=2, board="AhKdQc2s7h", button_position=1, big_blind=2),
                HandParticipantDetail(hand_id=1, uid=1, seat_position=0, hole_cards="AsAd", vpip=True, showed=False),
                HandParticipantDetail(hand_id=1, uid=2, seat_position=1, hole_cards="7c2d", vpip=False, showed=False),
                HandParticipantDetail(hand_id=2, uid=2, seat_position=1, hole_cards="KcKs", vpip=True, showed=True),
                HandParticipantDetail(hand_id=2, uid=3, seat_position=2, hole_cards="3c4d", vpip=True, showed=True),
            ])
    return sm


def _hands_endpoint(sm, nickname: str):
    store = SessionStore(TTL)
    sid, session = store.create(nickname, nickname, T0, uid={"alice": 1, "bob": 2, "carol": 3}[nickname])
    router = make_hands_router(lambda: sm, store, now=lambda: T0)
    return next(r.endpoint for r in router.routes if r.path == "/hands"), sid, session


async def test_own_cards_visible_others_hidden_unless_shown():
    sm = await _seeded()
    endpoint, sid, session = _hands_endpoint(sm, "alice")
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {"limit": 10}))["hands"]}
    h1 = {p["nickname"]: p for p in hands[1]["participants"]}
    assert h1["alice"]["hole_cards"] == ["As", "Ad"]  # 自己的牌
    assert h1["bob"]["hole_cards"] is None  # bob 没亮牌 → 别人看不到
    h2 = {p["nickname"]: p for p in hands[2]["participants"]}
    assert h2["bob"]["hole_cards"] == ["Kc", "Ks"] and h2["carol"]["hole_cards"] == ["3c", "4d"]  # 摊牌亮过
    assert hands[2]["board"] == ["Ah", "Kd", "Qc", "2s", "7h"]
    assert hands[2]["button_position"] == 1 and hands[2]["big_blind"] == 2
    assert h2["bob"]["seat_position"] == 1


@pytest.mark.parametrize("second", ["ThTs3s4hJd", "AhKdQc4hJd", "AhKdQc2sJd"])
async def test_both_history_views_include_public_second_board_without_other_audit_fields(second):
    from app.db.models import HandAudit
    from app.rest.stats import make_stats_router

    sm = await _seeded()
    async with sm.begin() as db:
        raw = json.dumps({"second_board": second, "players": [{"uid": 2, "private": "hidden"}]})
        db.add(HandAudit(hand_id=2, build="test", rules="{}", decisions="[]", settlement=raw))
    endpoint, sid, session = _hands_endpoint(sm, "bob")
    history = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {}))["hands"]}
    store = SessionStore(TTL)
    sid, session = store.create("bob", "bob", T0, uid=2)
    router = make_stats_router(lambda: sm, store, now=lambda: T0)
    endpoint = next(r.endpoint for r in router.routes if r.path == "/stats/me")
    stats = await call("/stats/me", endpoint, sid, session, {})
    recent = {h["id"]: h for h in stats["recent"]}
    for records in (history, recent):
        assert records[1]["second_board"] == []
        assert records[2]["board"] == ["Ah", "Kd", "Qc", "2s", "7h"]
        assert records[2]["second_board"] == [second[i:i+2] for i in range(0, 10, 2)]
        assert not ({"players", "settlement", "decisions", "rules"} & records[2].keys())
        assert "hidden" not in str(records)
    players = {p["nickname"]: p for p in history[2]["participants"]}
    assert players["carol"]["hole_cards"] is None
    assert players["bob"]["net"] == recent[2]["net"] == 20
    assert history[2]["final_pot"] == recent[2]["pot"] == 40


@pytest.mark.parametrize("raw", [
    None, "bad json", "[]", "{}", '{"second_board":42}', '{"second_board":"??KdQc4hJd"}',
    '{"second_board":"AhKdQc2s7h"}', '{"second_board":"ThTs3s4hAh"}', '{"second_board":"AhKdQcJdJd"}',
])
def test_invalid_second_board_is_omitted(raw):
    assert public_second_board("AhKdQc2s7h", raw) == ""


async def test_public_leaderboard_only_exposes_balances():
    sm = await _seeded()
    store = SessionStore(TTL)
    sid, session = store.create("alice", "alice", T0, uid=1)
    router = make_leaderboard_router(lambda: sm, store, now=lambda: T0)
    endpoint = next(r.endpoint for r in router.routes if r.path == "/leaderboard")
    result = await call("/leaderboard", endpoint, sid, session, {})
    assert result["total_points"] == 600
    assert [(row["rank"], row["nickname"], row["total_points"]) for row in result["entries"]] == [
        (1, "carol", 300), (2, "bob", 200), (3, "alice", 100),
    ]
    for row in result["entries"]:
        assert set(row) == {"rank", "nickname", "points", "table_points", "total_points", "credit_amount", "credit_count"}


def _row(hid, nick, net, *, when=_T, bb=2, vpip=True):
    return StatsRow(hid, when, bb, nick, 0, net, vpip)


def test_compute_stats_splits_losses_between_winners():
    # 一手里 carol 输 30,alice 赢 20、bob 赢 10 → carol 的 30 按 2:1 分给 alice、bob
    rows = [_row(1, "alice", 20), _row(1, "bob", 10), _row(1, "carol", -30)]
    by = {e.nickname: e for e in compute_stats(rows, None)}
    assert by["alice"].most_won_from.nickname == "carol" and by["alice"].most_won_from.amount == 20
    assert by["bob"].most_won_from.amount == 10
    assert by["carol"].most_lost_to.nickname == "alice" and by["carol"].most_lost_to.amount == 20
    assert by["alice"].most_lost_to is None


def test_compute_stats_since_filters_old_hands_and_handles_missing_details():
    old = _T - timedelta(days=2)
    rows = [_row(1, "alice", 50, when=old), _row(1, "bob", -50, when=old),
            _row(2, "alice", -5, bb=None, vpip=None), _row(2, "bob", 5, bb=None, vpip=None)]
    today = {e.nickname: e for e in compute_stats(rows, _T - timedelta(hours=1))}
    assert today["alice"].net == -5 and today["alice"].hands == 1
    assert today["alice"].vpip is None and today["alice"].bb_per_100 is None  # 旧手没明细
    total = {e.nickname: e for e in compute_stats(rows, None)}
    assert total["alice"].net == 45 and total["alice"].vpip == 1.0


async def test_mucked_and_one_card_shows_in_history():
    # 0116:hand2 起有 HandShown 行 → 按它给牌:bob 赢了亮两张;carol 输了只亮了一张(右边),另一张 None。
    from app.db.models import HandShown

    sm = await _seeded()
    async with sm() as s:
        async with s.begin():
            s.add_all([HandShown(hand_id=2, uid=2, cards="KcKs"), HandShown(hand_id=2, uid=3, cards="??4d")])
    endpoint, sid, session = _hands_endpoint(sm, "alice")
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {"limit": 10}))["hands"]}
    h2 = {p["nickname"]: p for p in hands[2]["participants"]}
    assert h2["bob"]["hole_cards"] == ["Kc", "Ks"]
    assert h2["carol"]["hole_cards"] == [None, "4d"]
    assert h2["carol"]["showed"] is True  # 打到了摊牌(统计用)照旧


async def test_mucked_loser_stays_hidden():
    from app.db.models import HandShown

    sm = await _seeded()
    async with sm() as s:
        async with s.begin():
            s.add(HandShown(hand_id=2, uid=2, cards="KcKs"))  # 只有赢家 bob 亮;carol 盖牌
    endpoint, sid, session = _hands_endpoint(sm, "alice")
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {"limit": 10}))["hands"]}
    h2 = {p["nickname"]: p for p in hands[2]["participants"]}
    assert h2["carol"]["hole_cards"] is None
    # carol 自己看得到自己的牌
    endpoint, sid, session = _hands_endpoint(sm, "carol")
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {"limit": 10}))["hands"]}
    assert {p["nickname"]: p for p in hands[2]["participants"]}["carol"]["hole_cards"] == ["3c", "4d"]


async def test_audited_cards_stay_private_without_an_explicit_show_even_after_rename():
    from app.db.models import HandAudit, HandShown

    sm = await _seeded()
    async with sm.begin() as db:
        db.add(HandAudit(hand_id=2, build="test", rules="{}", decisions="[]", settlement="{}"))
    endpoint, sid, session = _hands_endpoint(sm, "alice")
    session.nickname = "bob"  # 昵称已被另一账号占用，底牌权限按 uid
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {}, seq=1))["hands"]}
    assert all(p["hole_cards"] is None for p in hands[2]["participants"])
    assert {p["nickname"]: p["hole_cards"] for p in hands[1]["participants"]} == {
        "alice": ["As", "Ad"], "bob": None
    }
    async with sm.begin() as db:
        db.add(HandShown(hand_id=2, uid=2, cards="Kc??"))
    hands = {h["id"]: h for h in (await call("/hands", endpoint, sid, session, {}, seq=2))["hands"]}
    assert {p["nickname"]: p["hole_cards"] for p in hands[2]["participants"]} == {
        "bob": ["Kc", None], "carol": None
    }
