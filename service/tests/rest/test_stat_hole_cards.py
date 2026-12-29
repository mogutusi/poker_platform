"""逐手私牌按 UID 独立存取，旧库升级不会重算已入账的统计。"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, select

from app import gameconfig
from app.config import settings
from app.db.engine import make_engine, make_sessionmaker
from app.db.models import (
    ComboTotal, HandParticipantDetail, PlayerHandStat, PositionTotal, RivalShare, RivalTotal, StatProgress, User,
)
from app.db.stat_projection import StatWorker, backfill_hole_cards, project_stats
from app.db.stat_queries import load_player_totals, load_public_totals
from tests.rest.test_stat_projection import T, _add


async def _totals(sm):
    async with sm() as db:
        tables = (ComboTotal, PositionTotal, RivalShare, RivalTotal)
        return [(await db.execute(select(m.__table__).order_by(*m.__table__.primary_key))).all() for m in tables]


async def _recent(sm, uid, since=None):
    async with sm() as db:
        progress = await db.get(StatProgress, 1)
        rows = (await load_player_totals(db, since, progress.through, uid))[-1]
        return {r.hand_id: r.hole_cards for r in rows}


async def _seed_stats(sm):
    async with sm.begin() as db:
        db.add_all(User(id=i, nickname=n, points=100) for i, n in enumerate(("a", "b", "c"), 1))
    await _add(sm, 1, 5, legacy=True)
    async with sm.begin() as db:
        for hid, cards in ((2, "KdAs"), (3, "As??"), (4, "JdJd")):
            (await db.get(HandParticipantDetail, (hid, 1))).hole_cards = cards
    assert await project_stats(sm) == 5
    assert await _recent(sm, 1) == {1: None, 2: "KdAs", 3: None, 4: None, 5: "AsKs"}
    assert await _recent(sm, 2, T + timedelta(seconds=4)) == {4: "QdQc", 5: "QdQc"}
    async with sm() as db:
        row = await db.get(PlayerHandStat, (2, 1))
        assert row.combo == "AKo" and row.hole_cards == "KdAs"
        assert "KdAs" not in repr(row)
        assert not (await db.get(StatProgress, 1)).hole_cards_pending


async def _verify_legacy(sm, original):
    # 迁移只登记进度。回填前、回填中与回填后返回相同的私牌，不串用同手其他人的牌。
    expected = {1: None, 2: "KdAs", 3: None, 4: None, 5: "AsKs"}
    async with sm() as db:
        p = await db.get(StatProgress, 1)
        assert p.month_pending == p.hole_cards_pending == p.through == 5
        assert (await db.get(PlayerHandStat, (5, 1))).hole_cards is None
    assert await _recent(sm, 1) == expected
    assert await _recent(sm, 2, T + timedelta(seconds=4)) == {4: "QdQc", 5: "QdQc"}
    engine = sm.kw["bind"].sync_engine

    def interrupt(_conn, _cursor, statement, *args):
        if statement.lower().startswith("update statprogress"):
            raise RuntimeError("interrupted before cursor commit")

    event.listen(engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="interrupted before cursor commit"):
            await backfill_hole_cards(sm)
    finally:
        event.remove(engine, "before_cursor_execute", interrupt)
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).hole_cards_pending == 5
        assert (await db.get(PlayerHandStat, (5, 1))).hole_cards is None
    assert await backfill_hole_cards(sm)
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).hole_cards_pending == 3
        assert (await db.get(PlayerHandStat, (5, 1))).hole_cards == "AsKs"
        assert (await db.get(PlayerHandStat, (2, 1))).hole_cards is None
    assert await _recent(sm, 1) == expected
    assert await _totals(sm) == original

    # 模拟重启后有新手牌抵达，独立游标不回退也不漏掉新手牌。
    await _add(sm, 6, 1)
    await project_stats(sm)
    async with sm() as db:
        p = await db.get(StatProgress, 1)
        assert p.hole_cards_pending == 3 and p.month_pending == 5 and p.through == 6
        assert (await db.get(PlayerHandStat, (6, 1))).hole_cards == "AsKs"
    totals = await _totals(sm)
    worker = StatWorker(sm)
    task = asyncio.create_task(worker.run())
    try:
        async with asyncio.timeout(5):
            while True:
                async with sm() as db:
                    progress = await db.get(StatProgress, 1)
                    if not progress.hole_cards_pending and not progress.month_pending:
                        break
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not await backfill_hole_cards(sm)
    assert await _totals(sm) == totals
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).through == 6
        assert (await db.get(PlayerHandStat, (6, 1))).ordinal == 6
        january = datetime(2025, 12, 31, 16, tzinfo=timezone.utc)
        month = await load_public_totals(db, january, 6)
        assert month == await load_public_totals(db, None, 6)
        assert month[1]["emote_hands"] == month[1]["emotes"] == 0
    # 已完成的查询直接读统计行。无需为最近记录重新关联整张参与明细表。
    statements = []

    def track(_conn, _cursor, statement, *args):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", track)
    try:
        assert await _recent(sm, 1) == {**expected, 6: "AsKs"}
        assert await _recent(sm, 1, T + timedelta(seconds=4)) == {4: None, 5: "AsKs", 6: "AsKs"}
        assert not any("handparticipantdetail" in statement for statement in statements)
    finally:
        event.remove(engine, "before_cursor_execute", track)


async def test_card_projection_survives_schema_downgrade_and_incremental_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "cards.sqlite"
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "development")
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "live")
    monkeypatch.setattr(gameconfig.config, "STATS_BATCH_HANDS", 2)
    monkeypatch.setattr(gameconfig.config, "STATS_RECENT_LIMIT", 10)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{path}")
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    await asyncio.to_thread(command.upgrade, cfg, "head")
    engine = make_engine(f"sqlite+aiosqlite:///{path}")
    sm = make_sessionmaker(engine)
    try:
        await _seed_stats(sm)
        original = await _totals(sm)
        await engine.dispose()
        await asyncio.to_thread(command.downgrade, cfg, "6e7dab3f91c2")
        await asyncio.to_thread(command.upgrade, cfg, "head")
        await _verify_legacy(sm, original)
    finally:
        await engine.dispose()
