"""逐手机会、历史回填与统计接口查询成本的回归测试。"""

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call as mock_call

import pytest
from sqlalchemy import event, func, select

from app import gameconfig
from app.auth.session import SessionStore
from app.db import stat_projection as projection
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import (
    HandActionLog, HandDetail, HandParticipant, HandParticipantDetail, HandRecord, PlayerHandStat, RivalShare, User,
)
from app.db.queries import PlayerHandRow
from app.db.stat_queries import StatCache, load_player_totals, load_rank_totals, load_rank_users
from app.rest.leaderboard import _rank
from app.rest.stats import _player_stats, compute_player_stats, make_stats_router
from tests.rest._sealed import T0, TTL, call

T = datetime(2026, 1, 1, 10, 0, 0, 125000, tzinfo=timezone.utc)


@pytest.fixture
async def database():
    engine = make_engine("sqlite+aiosqlite://")
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        async with sm.begin() as db:
            db.add_all([User(id=i, nickname=nick, points=100) for i, nick in enumerate(("a", "b", "c"), 1)])
        yield sm
    finally:
        await engine.dispose()


async def _add(sm, first: int, count: int, *, legacy=False):
    # 奇偶手号分属两桌。前八手中 a 在 BTN 两次再加注，在 SB 三次有机会却未再加注。
    rows = []
    async with sm.begin() as db:
        for hid in range(first, first + count):
            when = T + timedelta(seconds=hid)
            db.add(HandRecord(id=hid, room=f"r{hid % 2}", dedupe_key=f"h{hid}", start_time=when,
                              end_time=when, final_pot=200))
        await db.flush()
        for hid in range(first, first + count):
            when = T + timedelta(seconds=hid)
            no_detail = legacy and hid == 1
            no_action = legacy and hid <= 2
            net = 30 if hid % 2 else -10
            showed = hid % 2 == 1 and not no_detail
            bb = None if no_detail else (10 if hid % 2 else 20)
            btn = None if no_detail else (0 if hid % 3 == 0 else 2)
            board = "2h3s4d" if showed else ""
            actions = [["pre_flop", 2, "raise", 60], ["pre_flop", 1, "call", 60]]
            if hid % 3 == 0:
                actions[1] = ["pre_flop", 1, "raise", 200]
                actions += [["flop", 2, "check", 0], ["flop", 1, "bet", 200]]
            if hid == 4:
                actions = [["pre_flop", 1, "fold", 0]]
            raw = None if no_action else json.dumps(actions)
            if raw:
                db.add(HandActionLog(hand_id=hid, actions=raw))
            if not no_detail:
                db.add(HandDetail(hand_id=hid, board=board, button_position=btn, big_blind=bb))
            for seat, delta in enumerate((net, 10, -net - 10)):
                db.add(HandParticipant(hand_id=hid, uid=seat + 1, initial_points=100, final_points=100 + delta))
                if not no_detail:
                    db.add(HandParticipantDetail(hand_id=hid, uid=seat + 1, seat_position=seat,
                                                 hole_cards=["AsKs", "QdQc", "7s2d"][seat],
                                                 vpip=hid != 4, showed=showed))
            rows.append(PlayerHandRow(hid, when, 200, net, bb, btn, board, None if no_detail else 0,
                                      None if no_detail else "AsKs", None if no_detail else hid != 4,
                                      None if no_detail else showed, () if no_detail else (0, 1, 2), raw))
    return rows


async def test_weighted_rates_legacy_hands_and_inclusive_since(database):
    sm = database
    rows = await _add(sm, 1, 8, legacy=True)
    cache = StatCache(load_player_totals, capacity=3)
    for since in (None, T + timedelta(seconds=3), T + timedelta(seconds=3, microseconds=1), T + timedelta(days=1)):
        stats = _player_stats("a", *(await cache.get(sm, since, 1)))
        assert stats == compute_player_stats("a", 1, rows, since)
    assert len(cache.data) == 3
    stats = _player_stats("a", *(await cache.get(sm, None, 1)))
    assert stats.summary.three_bet.model_dump() == {"made": 2, "chances": 5, "pct": 0.4}
    assert stats.summary.cbet.chances == 1
    assert stats.summary.vpip.chances == 7 and stats.summary.pfr.chances == 6
    assert stats.summary.bb_per_100 == 100.0  # (+3bb × 3 - 0.5bb × 4) / 7 × 100
    assert stats.combos[0].vpip_chances == 7
    assert all(r.hole_cards in (None, ["As", "Ks"]) for r in stats.recent)
    assert [r.hands for r in stats.positions] == [2, 5]


@pytest.mark.parametrize("delay_ms", [0, 7])
async def test_stat_budgets_from_env(database, monkeypatch, delay_ms):
    sm = database
    rows = await _add(sm, 1, 5)
    monkeypatch.setenv("STATS_BATCH_HANDS", "2")
    monkeypatch.setenv("STATS_BATCH_YIELD_MS", str(delay_ms))
    monkeypatch.setenv("STATS_GRAPH_POINTS", "2")
    monkeypatch.setenv("STATS_RECENT_LIMIT", "1")
    monkeypatch.setattr(gameconfig, "config", gameconfig.GameConfig(_env_file=gameconfig._ENV_DIR / "poker.env.example"))
    tracked = Mock(wraps=asyncio)
    monkeypatch.setattr(projection, "asyncio", tracked)
    cache = StatCache(load_player_totals, capacity=2)
    for since, first in ((None, 1), (T + timedelta(seconds=2), 2)):
        stats = _player_stats("a", *(await cache.get(sm, since, 1)))
        assert stats == compute_player_stats("a", 1, rows, since)
        assert stats.summary.hands == 6 - first
        assert [point.n for point in stats.graph] == [1, stats.summary.hands]
        assert [hand.id for hand in stats.recent] == [5]
    # 5 手分 3 批，完成最后一批后无需再等。命中同一截止手号不会重复回填。
    assert tracked.sleep.call_args_list == [mock_call(delay_ms / 1000)] * 2


async def test_bounded_backfill_graph_cache_and_increment(database, monkeypatch):
    for field in ("STATS_BATCH_HANDS", "STATS_BATCH_YIELD_MS", "STATS_GRAPH_POINTS", "STATS_RECENT_LIMIT"):
        monkeypatch.delenv(field, raising=False)
    baseline = gameconfig.GameConfig(_env_file=gameconfig._ENV_DIR / "poker.env.example")
    monkeypatch.setattr(gameconfig, "config", baseline)
    sm = database
    rows = await _add(sm, 1, 427)
    batches = []
    loop_thread = threading.get_ident()
    project = projection._project

    def track(hands, players):
        assert threading.get_ident() != loop_thread
        batches.append(len(hands))
        return project(hands, players)

    monkeypatch.setattr(projection, "_project", track)
    # 个人页和排行榜同时访问，也只投影一次。
    assert await asyncio.gather(projection.project_stats(sm), projection.project_stats(sm)) == [427, 427]
    assert sum(batches) == 427 and max(batches) <= gameconfig.STATS_BATCH_HANDS
    cache = StatCache(load_player_totals, capacity=2)
    data = await cache.get(sm, None, 1)
    assert await cache.get(sm, None, 1) is data
    stats = _player_stats("a", *data)
    assert stats == compute_player_stats("a", 1, rows, None)
    assert len(stats.graph) == 400 and stats.graph[0].n == 1 and stats.graph[-1].n == 427
    assert stats.graph[-1].net == stats.summary.net
    assert len(stats.recent) == 300 and [stats.recent[0].id, stats.recent[-1].id] == [427, 128]
    batches.clear()
    await _add(sm, 428, 1)
    new = _player_stats("a", *(await cache.get(sm, None, 1)))
    assert new.summary.hands == 428 and batches == [1]
    async with sm() as db:
        assert await db.scalar(select(func.count()).select_from(PlayerHandStat)) == 3 * 428


async def test_retry_rolls_back_both_tables_together(database, monkeypatch):
    sm = database
    await _add(sm, 1, 4)
    monkeypatch.setattr(gameconfig.config, "STATS_BATCH_HANDS", 2)
    engine = sm.kw["bind"].sync_engine
    writes = 0

    def fail_second(_conn, _cursor, statement, *args):
        nonlocal writes
        if statement.startswith("INSERT INTO rivalshare"):
            writes += 1
            if writes == 2:
                raise RuntimeError("interrupted")

    event.listen(engine, "before_cursor_execute", fail_second)
    try:
        with pytest.raises(RuntimeError, match="interrupted"):
            await projection.project_stats(sm)
    finally:
        event.remove(engine, "before_cursor_execute", fail_second)
    async with sm() as db:
        assert await db.scalar(select(func.max(PlayerHandStat.hand_id))) == 2
        assert await db.scalar(select(func.max(RivalShare.hand_id))) == 2
    assert await projection.project_stats(sm) == 4
    async with sm() as db:
        totals, pairs = await load_rank_totals(db, None, 4)
        assert totals[1]["net"] == 40
        assert sum(amount for _winner, _loser, amount in pairs) == 100


async def test_rank_cache_uses_fresh_names_points_and_cross_period_totals(database):
    sm = database
    await _add(sm, 1, 3)
    store = SessionStore(TTL)
    sid, session = store.create("a", "a", T0, uid=1)
    mine = make_stats_router(lambda: sm, store, now=lambda: T0).routes[0].endpoint
    cache = StatCache(load_rank_totals, 1)

    async def offline_top(since=None):
        totals, pairs = await cache.get(sm, since)
        return _rank(totals, pairs, await load_rank_users(sm, totals), 1)[0].model_dump()

    top = await offline_top()
    assert top["nickname"] == "a" and top["most_won_from"] == {"nickname": "c", "amount": 60}
    async with sm.begin() as db:
        (await db.get(User, 1)).points = 777
        (await db.get(User, 3)).nickname = "renamed"
    top = await offline_top()
    assert top["points"] == 777 and top["most_won_from"]["nickname"] == "renamed"
    since = T + timedelta(seconds=3)
    entry = await offline_top(since)
    details = await call("/stats/me", mine, sid, session, {"since": since.timestamp()}, seq=1)
    assert details["summary"]["net"] == entry["net"] == 30
    assert details["summary"]["hands"] == entry["hands"] == 1
    assert details["recent"][0]["hole_cards"] == ["As", "Ks"]

async def test_rollup_day_boundary_clock_step_and_bounded_fast_path(database, monkeypatch):
    """跨北京时间零点，一批中出现跨日和时钟回退。各路径都与离线逐手结果对比。"""
    from app.db.models import PositionTotal, ComboTotal, StatProgress, RivalTotal
    from app.db.stat_totals import day_start
    import sys

    sm = database
    midnight = datetime(2026, 1, 1, 16, tzinfo=timezone.utc)
    assert day_start(midnight) == int(midnight.timestamp())
    monkeypatch.setattr(sys.modules[__name__], "T", midnight - timedelta(seconds=4))
    rows = await _add(sm, 1, 2)
    cache = StatCache(load_player_totals, capacity=2)
    assert _player_stats("a", *(await cache.get(sm, None, 1))) == compute_player_stats("a", 1, rows, None)
    rows += await _add(sm, 3, 6)
    queries = []
    def capture(_conn, _cursor, statement, *args):
        queries.append(statement.lower())
    await projection.project_stats(sm)
    engine = sm.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        for since in (None, midnight):
            stats = _player_stats("a", *(await cache.get(sm, since, 1)))
            assert stats == compute_player_stats("a", 1, rows, since)
            totals, _ = await StatCache(load_rank_totals, capacity=1).get(sm, since)
            assert totals[1]["net"] == stats.summary.net
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert stats.summary.hands == 5
    assert all("row_number()" not in q and "from rivalshare" not in q for q in queries)
    assert all("sum(" not in q for q in queries if "from playerhandstat" in q)
    assert any("playerhandstat.ordinal in" in q for q in queries)
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).through == 8
        for model in (PositionTotal, ComboTotal, RivalTotal):
            assert await db.scalar(select(func.count()).select_from(model).where(model.daily.is_(True)))
    # 新结算的手带较早时间戳，日曲线应回退到精确过滤，不能取最后 N 手。
    monkeypatch.setattr(sys.modules[__name__], "T", midnight - timedelta(seconds=12))
    rows += await _add(sm, 9, 1)
    stats = _player_stats("a", *(await cache.get(sm, midnight, 1)))
    assert stats == compute_player_stats("a", 1, rows, midnight)
    async with sm() as db:
        assert not (await db.get(StatProgress, 1)).day_contiguous
    monkeypatch.setattr(sys.modules[__name__], "T", midnight + timedelta(days=1))
    rows += await _add(sm, 10, 1)
    daily = midnight + timedelta(days=1)
    stats = _player_stats("a", *(await cache.get(sm, daily, 1)))
    assert stats.summary.hands == 1
    assert stats == compute_player_stats("a", 1, rows, daily)
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).day_contiguous


async def test_rebuild_existing_old_facts_without_duplicating_totals(database):
    from sqlalchemy import delete, update
    from app.db.models import PositionTotal, ComboTotal, RivalTotal, StatProgress, MonthlyTotal

    sm = database
    rows = await _add(sm, 1, 80, legacy=True)
    await projection.project_stats(sm)
    async with sm.begin() as db:
        for model in (PositionTotal, ComboTotal, RivalTotal, MonthlyTotal, StatProgress):
            await db.execute(delete(model))
        await db.execute(update(PlayerHandStat).values(ordinal=None, net_through=None, sd_through=None))
    assert await projection.project_stats(sm) == 80
    stats = _player_stats("a", *(await StatCache(load_player_totals, 1).get(sm, None, 1)))
    assert stats == compute_player_stats("a", 1, rows, None)
    async with sm() as db:
        assert await db.scalar(select(func.count()).select_from(PlayerHandStat)) == 240
        assert await db.scalar(select(func.sum(MonthlyTotal.hands))) == 240


async def test_backfill_reports_progress_without_waiting_for_stats_lock(database, monkeypatch):
    sm = database
    await _add(sm, 1, 3)
    store = SessionStore(TTL)
    sid, session = store.create("a", "a", T0, uid=1)
    mine = make_stats_router(lambda: sm, store, now=lambda: T0).routes[0].endpoint
    entered, release = asyncio.Event(), asyncio.Event()
    read = projection._read_batch

    async def paused(*args):
        entered.set()
        await release.wait()
        return await read(*args)

    monkeypatch.setattr(projection, "_read_batch", paused)
    monkeypatch.setattr(gameconfig.config, "STATS_BATCH_HANDS", 1)
    job = asyncio.create_task(projection.project_stats(sm))
    params = {"report_progress": True}
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            assert await call("/stats/me", mine, sid, session, params, seq=1) == {"backfill_percent": 0}
    finally:
        release.set()
        await job
    assert projection.backfill_percent(sm) is None
    assert (await call("/stats/me", mine, sid, session, params, seq=3))["summary"]["hands"] == 3


async def test_malformed_legacy_metrics_do_not_block_settlements(database, caplog):
    sm = database
    await _add(sm, 1, 2)
    async with sm.begin() as db:
        (await db.get(HandActionLog, 1)).actions = "invalid-actions-body"
        (await db.get(HandParticipantDetail, (1, 1))).hole_cards = "zzzz"
    stats = _player_stats("a", *(await StatCache(load_player_totals, 1).get(sm, None, 1)))
    assert stats.summary.hands == 2 and stats.summary.net == 20
    assert stats.summary.pfr.chances == 1 and stats.summary.vpip.chances == 2
    assert "invalid-actions-body" not in caplog.text and "zzzz" not in caplog.text
    assert "invalid legacy combo hand_id=1" in caplog.text
    assert "invalid legacy actions hand_id=1" in caplog.text


async def test_background_statistics_catch_up_then_sleep(tmp_path):
    from app.db.models import StatProgress
    from app.shell.lifespan import DevShell

    app = DevShell(make_engine(f"sqlite+aiosqlite:///{tmp_path}/stats.db"))
    await app.setup()
    async with app.sessionmaker.begin() as db:
        db.add_all([User(id=i, nickname=nick) for i, nick in enumerate(("a", "b", "c"), 1)])
    await _add(app.sessionmaker, 1, 3)
    app.start()
    try:
        for n in (3, 4):
            async with asyncio.timeout(5):
                while True:
                    async with app.sessionmaker() as db:
                        progress = await db.get(StatProgress, 1)
                        if progress and progress.through == n:
                            break
                    await asyncio.sleep(0.01)
            assert not app.stats.dirty.is_set()
            if n == 3:
                await _add(app.sessionmaker, 4, 1)
                app.balances.stats_dirty.set()
        assert app.health()["statistics_failures"] == 0
    finally:
        await app.stop()
    assert app._stats_task.done()
