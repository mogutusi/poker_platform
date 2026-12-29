"""公开牌桌排名、独立资金口径、自然月边界和私牌隔离。"""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import gameconfig
from app.auth.session import SessionStore
from app.core.commands import RitVote, StartHand
from app.core.enums import PlayerActionType
from app.core.events import Broadcast, Persist
from app.core.records import HandRecordWrite
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import (
    ChipGrant, ChipRequest, DirectGrant, HandActionLog, HandAudit, HandDetail, HandEmoteCount, HandParticipant,
    HandParticipantDetail, HandRecord, TableBalance, User, WalletEntry,
)
from app.db.orm_persister import OrmPersister
from app.rest.leaderboard import _BALANCE_METRICS, _TABLE_METRICS, make_leaderboard_router
from app.shell.journal import BalanceView
from app.wire.server import SevenDeuceBounty
from tests.builders import act, card, deck_for, make_table, run, seat
from tests.rest._sealed import TTL, call, seal_req

START = datetime(2025, 12, 31, 16, tzinfo=timezone.utc)
TIME = (START + timedelta(days=10)).timestamp()


@pytest.fixture
async def ranks():
    engine = make_engine("sqlite+aiosqlite://")
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        async with sm.begin() as db:
            for i, name in enumerate(("A", "B", "C"), 1):
                db.add(User(id=i, name=f"private{i}", nickname=name, points=100 * i))
            await db.flush()
            for h, emotes in enumerate(((None, None, None), (3, 0, None), (1, 0, None)), 1):
                when = START + timedelta(seconds=h - 2)
                db.add(HandRecord(id=h, dedupe_key=f"r:{h}", room="room", start_time=when, end_time=when, final_pot=90))
                await db.flush()
                db.add(HandDetail(hand_id=h, board="2s3s4s", big_blind=2, button_position=0))
                db.add(HandActionLog(hand_id=h, actions=json.dumps([
                    ["pre_flop", 2, "raise", 6], ["pre_flop", 1, "raise" if h == 2 else "call", 12],
                    ["flop", 1, "bet", 10], ["flop", 2, "call", 10],
                ])))
                for uid, net in enumerate(((40, -20, -20) if h == 1 else (5, 5, -10)), 1):
                    db.add(HandParticipant(hand_id=h, uid=uid, initial_points=50, final_points=50 + net))
                    db.add(HandParticipantDetail(hand_id=h, uid=uid, seat_position=uid - 1,
                                                 hole_cards=("AsKs", "7c2d", "TcTd")[uid - 1],
                                                 emotes=emotes[uid - 1], showed=False, vpip=True))
        store = SessionStore(TTL)
        sid, session = store.create("private2", "B", TIME, uid=2)
        views = {}
        router = make_leaderboard_router(lambda: sm, store, now=lambda: TIME, views=views)
        routes = {route.path: route.endpoint for route in router.routes}
        seq = 0

        async def get(path="/leaderboard/stats", **params):
            nonlocal seq
            seq += 1
            return await call(path, routes[path], sid, session, params, seq=seq)
        yield get, sm, views, routes, session
    finally:
        await engine.dispose()


async def test_month_start_in_beijing_and_never_reveal_hole_cards(ranks):
    get, sm, *_ = ranks
    board = await get(period="month")
    assert board["current_month"] == board["month"] == "2026-01"
    a, b, c = board["entries"]
    assert [(x["nickname"], x["rank"], x["summary"]["net"]) for x in (a, b, c)] == [
        ("A", 1, 10), ("B", 1, 10), ("C", 3, -20),
    ]
    assert a["summary"]["three_bet"] == {"chances": 2, "made": 1, "pct": 0.5}
    assert [e["emotes_per_hand"] for e in board["entries"]] == [2, 0, None]
    prev = await get(period="month", month="2025-12")
    assert prev["entries"][0]["summary"]["hands"] == 1
    assert prev["entries"][0]["emotes_per_hand"] is None
    all_time = await get()
    assert all_time["entries"][0]["summary"]["hands"] == 3
    assert all_time["entries"][0]["emotes_per_hand"] == 2
    assert all_time["entries"][0]["emote_hands"] == 2
    public = json.dumps([board, prev, all_time])
    for key in ("hole_cards", "combo", "recent", "private", "AsKs", "7c2d", "TcTd", "AKs", "72o", "uid", "actions"):
        assert key not in public
    async with sm.begin() as db:
        (await db.get(User, 1)).nickname = "A-new"
    assert (await get())["entries"][0]["nickname"] == "A-new"


async def test_rivals_use_current_names_split_winners_and_rank_before_limit(ranks):
    get, sm, *_ = ranks
    # 第一手 A 从 B、C 各赢 20，后两手 A 和 B 各从 C 赢 5。
    board = await get(metric="most_won_from")
    a, b, c = board["entries"]
    assert [e["rank"] for e in board["entries"]] == [1, 2, None]
    assert a["most_won_from"] == {"nickname": "C", "amount": 30}
    assert a["most_lost_to"] is None and c["most_won_from"] is None
    assert b["most_won_from"] == {"nickname": "C", "amount": 10}
    assert b["most_lost_to"] == {"nickname": "A", "amount": 20}
    assert c["most_lost_to"] == {"nickname": "A", "amount": 30}
    assert (await get(metric="most_lost_to", limit=1))["entries"] == [{**c, "rank": 1}]
    assert [e["nickname"] for e in (await get(metric="most_lost_to", order="asc"))["entries"]] == ["B", "C", "A"]
    prev = dict(period="month", month="2025-12", position="BTN")
    row, = (await get(**prev))["entries"]
    assert row["most_won_from"] == {"nickname": "B", "amount": 20}
    async with sm.begin() as db:
        (await db.get(User, 2)).nickname = "Z"
    row, = (await get(**prev))["entries"]
    assert row["most_won_from"] == {"nickname": "C", "amount": 20}
    row, = (await get(period="month", position="BB"))["entries"]
    assert row["most_lost_to"] == {"nickname": "A", "amount": 10}
    assert row["most_won_from"] is None


async def test_rivals_net_both_directions_only_when_the_ranked_player_has_selected_position(ranks):
    get, sm, *_ = ranks
    async with sm.begin() as db:
        # B 先输给 A 20，再赢回 8 和 12；最后一手换庄，B 不再是 SB。
        for h, amount in ((2, 8), (3, 12)):
            for uid, delta in enumerate((-amount, amount, 0), 1):
                (await db.get(HandParticipant, (h, uid))).final_points = 50 + delta
        (await db.get(HandDetail, 3)).button_position = 1
    b = next(e for e in (await get())["entries"] if e["nickname"] == "B")
    assert b["most_won_from"] is b["most_lost_to"] is None
    b = next(e for e in (await get(position="SB"))["entries"] if e["nickname"] == "B")
    assert b["most_won_from"] is None
    assert b["most_lost_to"] == {"nickname": "A", "amount": 12}
    b = next(e for e in (await get(period="month", position="SB"))["entries"] if e["nickname"] == "B")
    assert b["most_won_from"] == {"nickname": "A", "amount": 8}
    assert b["most_lost_to"] is None


async def test_emote_usage_by_current_nickname_position_and_beijing_month(ranks, monkeypatch):
    get, sm, *_ = ranks
    assert (await get(emote_usage=True))["entries"] == []  # 旧版本总数不能推断具体种类
    async with sm.begin() as db:
        db.add_all([
            HandEmoteCount(hand_id=1, uid=2, emote="e", count=2),
            HandEmoteCount(hand_id=2, uid=1, emote="e", count=2),
            HandEmoteCount(hand_id=2, uid=1, emote="67", count=1),
            HandEmoteCount(hand_id=2, uid=2, emote="siu", count=2),
            HandEmoteCount(hand_id=3, uid=1, emote="67", count=1),
        ])
    ordinary = await get()
    assert await get(emote_usage=True, report_progress=True) == dict(
        current_month="2026-01", period="all", month=None, position=None,
        entries=[dict(emote="e", count=4), dict(emote="67", count=2), dict(emote="siu", count=2)],
    )
    assert (await get(emote_usage=True, period="month", month="2025-12"))["entries"] == [
        dict(emote="e", count=2),
    ]
    a = [dict(emote="67", count=2), dict(emote="e", count=2)]
    assert (await get(emote_usage=True, nickname="A"))["entries"] == a
    assert (await get(emote_usage=True, period="month", position="BTN"))["entries"] == a
    assert (await get(emote_usage=True, nickname="A", period="month", position="SB"))["entries"] == []
    assert await get() == ordinary
    async with sm.begin() as db:
        (await db.get(User, 1)).nickname = "A-new"
    assert (await get(emote_usage=True, nickname="A"))["entries"] == []
    assert (await get(emote_usage=True, nickname="A-new"))["entries"] == a
    assert (await get(emote_usage=True, nickname="private1"))["entries"] == []
    monkeypatch.setattr("app.rest.leaderboard.backfill_percent", lambda sm: 37)
    assert await get(emote_usage=True, report_progress=True) == {"backfill_percent": 37}


async def test_emote_usage_requires_explicit_filter_and_valid_options(ranks):
    get, *_ = ranks
    for params in ({"emote_usage": 1}, {"emote_usage": False}, {"nickname": "A"},
                   {"emote_usage": True, "limit": 3}, {"emote_usage": True, "report_progress": 1},
                   *({"emote_usage": True, "nickname": n} for n in (None, [], 0, "", " ", "x" * 51, "\x00"))):
        with pytest.raises(HTTPException) as error:
            await get(**params)
        assert error.value.status_code == 400


async def test_thinking_time_is_weighted_by_actions_and_sorted_before_limit(ranks):
    get, sm, *_ = ranks
    async with sm.begin() as db:
        # 手 1 无审计。手 2 中 A 思考 1.25、2.75 秒，手 3 为 8 秒，B 两次均即时行动。
        for hid in (2, 3):
            hand = await db.get(HandRecord, hid)
            hand.start_time = hand.end_time - timedelta(seconds=12)
            steps = [(2, "raise", 0), (1, "call", 1.25), (2, "check", 1.25), (1, "bet", 4)] if hid == 2 else [
                (1, "fold", 8),
            ]
            start = hand.start_time.replace(tzinfo=timezone.utc)
            decisions = [dict(uid=uid, reason="player", action=action, at=(start + timedelta(seconds=t)).isoformat())
                         for uid, action, t in steps]
            db.add(HandAudit(hand_id=hid, build="test", rules="{}", settlement="{}", decisions=json.dumps(decisions)))

    metric = "avg_think_seconds"
    for period in ("all", "month"):
        result = await get(metric=metric, period=period)
        assert [(r["nickname"], r[metric], r["think_samples"], r["rank"]) for r in result["entries"]] == [
            ("A", 4, 3, 1), ("B", 0, 2, 2), ("C", None, 0, None),
        ]
        assert all(key not in json.dumps(result) for key in ("decisions", "think_us", "reason", "uid"))
        asc = await get(metric=metric, order="asc", period=period)
        assert [r["nickname"] for r in asc["entries"]] == ["B", "A", "C"]
        assert (await get(metric=metric, order="asc", period=period, limit=1))["entries"] == asc["entries"][:1]
        a, = (await get(metric=metric, period=period, position="BTN"))["entries"]
        assert a[metric] == 4 and a["think_samples"] == 3
    previous = await get(metric=metric, period="month", month="2025-12")
    assert all(r["rank"] is None and r[metric] is None and not r["think_samples"] for r in previous["entries"])


async def test_seven_deuce_needs_rule_and_pot_win_even_when_bonus_is_zero(ranks):
    get, sm, *_ = ranks
    async with sm.begin() as db:
        for hid in (1, 2, 3):
            # B 三手都拿 27。第一手未开规则，第二手分池、奖励抵消，第三手只拿到退注。
            if hid == 2:
                (await db.get(HandParticipantDetail, (hid, 2))).hole_cards = "2h7h"
            players = [
                dict(uid=1, winnings=20, bounty=0),
                dict(uid=2, winnings=5 if hid != 3 else 0, refund=8, bounty=0),
            ]
            db.add(HandAudit(hand_id=hid, build="test", rules=json.dumps({"seven_deuce": hid != 1}),
                             decisions="[]", settlement=json.dumps({"players": players, "second_board": "2d3h4s5s6h"})))
    metric = "seven_deuce_wins"
    for period in ("all", "month"):
        result = await get(metric=metric, period=period)
        expected = [("B", 1, 1), ("A", 0, 2), ("C", 0 if period == "all" else None, 2 if period == "all" else None)]
        assert [(r["nickname"], r[metric], r["rank"]) for r in result["entries"]] == expected
        b, = (await get(metric=metric, period=period, position="SB"))["entries"]
        assert b[metric] == 1
        assert all(key not in json.dumps(result) for key in ("hole_cards", "combo", "2h7h", "72s", "settlement"))
    previous = await get(metric=metric, period="month", month="2025-12")
    assert all(r[metric] == 0 for r in previous["entries"])
    assert [r["nickname"] for r in (await get(metric=metric, order="asc", period="month"))["entries"]] == ["A", "B", "C"]


@pytest.mark.parametrize("split", [False, True])
async def test_seven_deuce_zero_net_bonus_from_deal_to_leaderboard(ranks, split):
    get, sm, *_ = ranks
    world = make_table({0: seat("A", 100, new_here=False), 1: seat("B", 100, new_here=False)}, button=1)
    for uid, nick in enumerate(("A", "B"), 1):
        world.users[nick] = replace(world.users[nick], uid=uid)
    world.rooms["r1"].seven_deuce = True
    second = (card("2h"), card("7d")) if split else (card("Ac"), card("Ad"))
    deck = deck_for([(card("7c"), card("2d")), second], [card(c) for c in ("7s", "7h", "3s", "4d", "9d")])
    world, _, err = run(world, StartHand(origin="A", seat=0, started_at=START, deck=deck))
    assert err is None
    for nick in ("A", "B"):
        world, _, err = act(world, origin=nick, action=PlayerActionType.BET, bet_amount=100)
        assert err is None
    _, events, err = run(world, RitVote(origin="A", agree=False))
    assert err is None
    awards = [e.msg for e in events if isinstance(e, Broadcast) and isinstance(e.msg, SevenDeuceBounty)]
    assert [a.nickname for a in awards] == (["A", "B"] if split else ["A"])
    if not split:
        assert awards[0].total == 0  # 对手全下输光，仍然触发规则
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    assert all(p["bounty"] == 0 for p in record.settlement["players"])
    async with sm.begin() as db:
        await OrmPersister(sm)._insert_hand_record(db, replace(record, end_time=START + timedelta(seconds=20)))
    metric = "seven_deuce_wins"
    result = await get(metric=metric)
    assert {r["nickname"]: r[metric] for r in result["entries"]} == {"A": 1, "B": int(split), "C": None}


async def test_every_public_column_sorts_before_limit_and_missing_is_always_last(ranks):
    get, *_ = ranks
    for metric in sorted(_TABLE_METRICS):
        for order in ("asc", "desc"):
            result = await get(metric=metric, order=order, period="month")
            assert result["metric"] == metric and result["order"] == order
            scores = []
            for entry in result["entries"]:
                value = entry.get(metric, entry["summary"].get(metric))
                if metric.endswith(("_made", "_chances")):
                    name, part = metric.rsplit("_", 1)
                    ratio = entry["summary"][name]
                    value = ratio[part] if part == "chances" or ratio["chances"] else None
                if isinstance(value, dict):
                    value = value["amount"] if metric in ("most_won_from", "most_lost_to") else value["pct"]
                if metric == "emotes" and entry["emote_hands"] == 0:
                    value = None
                if value is not None:
                    scores.append(value)
            assert scores == sorted(scores, reverse=order == "desc")
            assert [e["rank"] for e in result["entries"]] == [
                scores.index(v) + 1 for v in scores
            ] + [None] * (3 - len(scores))
    by_emote = await get(metric="emotes_per_hand", order="asc")
    assert [r["nickname"] for r in by_emote["entries"]] == ["B", "A", "C"]
    assert (await get(metric="emotes_per_hand", order="asc", limit=1))["entries"] == by_emote["entries"][:1]


async def test_positions_and_maximum_page_size(ranks, monkeypatch):
    get, *_ = ranks
    monkeypatch.setattr(gameconfig.config, "LEADERBOARD_MAX_LIMIT", 2)
    for path in ("/leaderboard", "/leaderboard/stats"):
        result = await get(path, full=True)
        assert result["truncated"] and len(result["entries"]) == 2
    for period, hands in (("month", 2), ("all", 3)):
        for pos, name in (("BTN", "A"), ("SB", "B"), ("BB", "C")):
            result = await get(position=pos, period=period, full=True)
            assert result["position"] == pos and not result["truncated"]
            row, = result["entries"]
            assert row["nickname"] == name and row["summary"]["hands"] == hands
        assert (await get(position="CO", period=period, full=True))["entries"] == []


async def test_public_funding_uses_settled_grants_only_and_does_not_double_count(ranks, monkeypatch):
    get, sm, views, *_ = ranks
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "live")
    async with sm.begin() as db:
        db.add(TableBalance(uid=1, room="r", points=250))
        db.add_all([
            ChipRequest(id=8, uid=2, amount=65, created_at=START, status="approved"),
            ChipRequest(id=9, uid=1, amount=500, created_at=START, status="pending"),
        ])
        await db.flush()
        db.add(DirectGrant(request_id=8, client_id="secret-request-id", reason="private admin note"))
        for n, uid, value in ((1, 1, 17), (2, 2, 20), (3, 2, 65)):
            db.add(ChipGrant(id=n, target_uid=uid, admin_uid=3, grant_key="req:8" if n == 3 else f"req:{n}",
                             room="", amount=value, applied="account", created_at=START + timedelta(seconds=n - 2)))
        for i, kind in enumerate(("withdrawal", "hand", "direct_grant", "BuyIn"), 1):
            db.add(WalletEntry(id=i, uid=2, actor_uid=3, reference="private", kind=kind, created_at=START,
                               points=210, points_before=145, table_points=0, table_before=0))
    views[1] = BalanceView("A", 200, 180)
    by_total = await get("/leaderboard", limit=1)
    assert by_total["total_points"] == 880  # 200 + 180 + 200 + 300，limit 仅作用于榜单
    assert by_total["entries"] == [dict(rank=1, nickname="A", points=200, table_points=180,
                                        total_points=380, credit_count=1, credit_amount=17)]
    views.clear()
    for metric in _BALANCE_METRICS:
        rows = (await get("/leaderboard", metric=metric, order="asc"))["entries"]
        assert [r[metric] for r in rows] == sorted(r[metric] for r in rows)
    month = await get("/leaderboard", period="month", metric="credit_amount")
    assert [r["credit_amount"] for r in month["entries"]] == [85, 0, 0]
    assert [r["rank"] for r in month["entries"]] == [1, 2, 2]
    path = "/leaderboard/credits"
    page = await get(path, limit=2)
    assert page["next_before"] == 2
    assert [e["kind"] for e in page["entries"]] == ["direct_grant", "grant"]
    assert [e["amount"] for e in page["entries"]] == [65, 20]
    assert all(set(e) == {"nickname", "kind", "created_at", "amount", "id"} for e in page["entries"])
    older = await get(path, before=page["next_before"], limit=2)
    assert older["next_before"] is None and older["entries"][0]["amount"] == 17
    assert (await get(path, period="month", month="2025-12"))["entries"] == older["entries"]
    assert "private" not in json.dumps([page, older, month])
    assert (await get())["entries"][0]["summary"]["net"] == 50


async def test_trial_initial_credits_separate_from_actual_recharge(ranks, monkeypatch):
    get, sm, *_ = ranks
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    async with sm.begin() as db:
        for i, kind in enumerate(("initial_credit", "withdrawal", "refund"), 1):
            db.add(WalletEntry(id=i, uid=1, kind=kind, reference="private", created_at=START,
                               points_before=0, points=20000, table_before=0, table_points=0))
    entries = (await get("/leaderboard/credits"))["entries"]
    assert len(entries) == 1 and entries[0]["kind"] == "initial_credit" and entries[0]["amount"] == 20000
    assert all(row["credit_count"] == row["credit_amount"] == 0 for row in (await get("/leaderboard"))["entries"])


async def test_all_public_routes_require_login_and_exact_parameters(ranks):
    get, _, _, routes, session = ranks
    for path, endpoint in routes.items():
        with pytest.raises(HTTPException) as exc:
            await endpoint(seal_req(path, "missing", session, 1, {}))
        assert exc.value.status_code == 401
        for params in (dict(user="A"), dict(limit=True), dict(full="1"), dict(full=True, limit=1),
                       dict(position="AKs"), dict(position=None), dict(metric="combo_made"), dict(month="2026-01"),
                       dict(period="month", month="2026-02"), dict(period="month", month="2026-00"),
                       dict(period="today"), dict(metric="hole_cards"), dict(metric=["net"])):
            with pytest.raises(HTTPException) as exc:
                await get(path, **params)
            assert exc.value.status_code == 400
