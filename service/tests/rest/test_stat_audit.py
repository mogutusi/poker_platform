"""玩家决策计时、27 胜局和旧审计回填。"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import delete, event, select

from app import gameconfig
from app.config import settings
from app.db.engine import make_engine, make_sessionmaker
from app.db.models import HandAudit, HandRecord, MonthlyTotal, PlayerHandStat, PositionTotal, StatProgress, User
from app.db.stat_audit import thinking_times
from app.db.stat_projection import backfill_months, project_stats
from app.db.stat_queries import load_public_totals
from app.db.stat_totals import add_legacy_months
from tests.rest.test_stat_projection import T, _add


def _action(uid, seconds, action="check", reason="player", **extra):
    at = (T + timedelta(seconds=seconds)).isoformat()
    return dict(uid=uid, at=at, action=action, reason=reason, **extra)


def test_only_deliberate_actions_count_and_out_of_turn_leaves_do_not_restart_the_clock():
    raw = json.dumps([
        _action(1, 0, "raise"), _action(2, 2, "fold", "leave_room", in_turn=False),
        _action(3, 4.123456, "call"), _action(1, 34, "check", "action_timeout"),
        _action(3, 35, "bet"), _action(1, 65, "fold", "offline_timeout"),
        _action(4, 67, "fold", "offline_cleanup", in_turn=True), _action(5, 69, "fold"),
        _action(3, 72, "rit_yes"), _action(5, 73, "rit_no"), _action(0, 74, "run_once", "rit_timeout"),
    ])
    assert thinking_times(T.replace(tzinfo=None), T + timedelta(seconds=80), raw) == {
        1: (0, 1), 3: (5_123_456, 2), 5: (2_000_000, 1),
    }


def test_legacy_missing_or_unreliable_timestamps_do_not_become_think_time():
    end = T + timedelta(seconds=30)
    for raw in (None, "", "not-json", "{}", "[null]", "[]"):
        assert thinking_times(T, end, raw) == {}
    raw = json.dumps([
        _action(1, 1, "fold", "leave_room"), _action(2, 5), _action(3, 6),
        _action(4, 5), {"uid": 5, "action": "check", "reason": "player", "at": "invalid"},
        _action(6, 10), _action(3, 12), _action(7, 90),
    ])
    assert thinking_times(T, end, raw) == {3: (3_000_000, 2)}


async def _seed_audits(sm):
    async with sm.begin() as db:
        db.add_all(User(id=i, nickname=n, points=100) for i, n in enumerate(("A", "B", "C"), 1))
    await _add(sm, 1, 5)
    async with sm.begin() as db:
        for hid in (1, 3, 4, 5):
            (await db.get(HandRecord, hid)).start_time = T
            players = [{"uid": uid, "winnings": 20, "bounty": 0} for uid in (1, 2, 3)]
            db.add(HandAudit(hand_id=hid, build="test", rules=json.dumps({"seven_deuce": hid != 4}),
                             decisions=json.dumps([_action(3, hid, "raise")]), settlement=json.dumps({"players": players})))
    assert await project_stats(sm) == 5


async def _snapshot(sm):
    async with sm() as db:
        return [(await db.execute(select(m.__table__).order_by(*m.__table__.primary_key))).mappings().all()
                for m in (PlayerHandStat, PositionTotal, MonthlyTotal)]


async def _verify_backfill(sm):
    january = datetime(2025, 12, 31, 16, tzinfo=timezone.utc)
    async with sm.begin() as db:
        progress = await db.get(StatProgress, 1)
        assert progress.audit_pending == progress.through == 5
        # 更早一次升级的月份汇总也还没补完，旧月份不得重复计入。
        await db.execute(delete(MonthlyTotal))
        await add_legacy_months(db, 3, 5)
        progress.month_pending = 2
    engine = sm.kw["bind"].sync_engine

    def interrupt(_conn, _cursor, statement, *args):
        if statement.lower().startswith("update monthlytotal"):
            raise RuntimeError("interrupt audit batch")

    event.listen(engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="interrupt audit batch"):
            await project_stats(sm)
    finally:
        event.remove(engine, "before_cursor_execute", interrupt)
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).audit_pending == 5
        assert (await db.get(PlayerHandStat, (5, 3))).think_samples == 0
    assert await project_stats(sm) == await project_stats(sm) == 5
    async with sm() as db:
        assert (await db.get(StatProgress, 1)).audit_pending == 0
        totals = await load_public_totals(db, None, 5)
        assert totals == await load_public_totals(db, january, 5)
        assert totals[3]["think_samples"] == 4 and totals[3]["think_us"] == 13_000_000
        assert totals[3]["seven_deuce_wins"] == 3 and totals[3]["seven_deuce_hands"] == 4
    while await backfill_months(sm):
        pass
    async with sm() as db:
        assert totals == await load_public_totals(db, january, 5)


async def test_audit_backfill_matches_new_projection_and_is_restartable(tmp_path, monkeypatch):
    path = tmp_path / "audit.sqlite"
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "development")
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "live")
    monkeypatch.setattr(gameconfig.config, "STATS_BATCH_HANDS", 2)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{path}")
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    await asyncio.to_thread(command.upgrade, cfg, "head")
    engine = make_engine(f"sqlite+aiosqlite:///{path}")
    sm = make_sessionmaker(engine)
    try:
        await _seed_audits(sm)
        original = await _snapshot(sm)
        await engine.dispose()
        await asyncio.to_thread(command.downgrade, cfg, "9a73f28e40cb")
        await asyncio.to_thread(command.upgrade, cfg, "head")
        await _verify_backfill(sm)
        assert original == await _snapshot(sm)
    finally:
        await engine.dispose()
