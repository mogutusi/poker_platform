"""公开统计按手尾时间归入北京时间自然月。只计参与者有效广播的表情。"""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, event, select

from app import gameconfig
from app.core.commands import RitVote, SendEmote
from app.core.domain import UserState
from app.core.enums import UserStatus
from app.core.events import Broadcast, Persist
from app.core.records import HandRecordWrite
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.ledger import Settlement
from app.db.models import (
    ComboTotal, HandEmoteCount, HandParticipantDetail, MonthlyTotal, PlayerHandStat, PositionTotal,
    RivalShare, RivalTotal, StatCounts, StatProgress, User,
)
from app.db.orm_persister import OrmPersister
from app.db.stat_projection import backfill_months, project_stats
from app.db.stat_queries import load_public_totals
from app.shell.recovery import _SETTLEMENT
from app.wire.server import EmoteShown
from tests.builders import run, seat
from tests.core.test_rit_bounty_admin import allin_on_flop

DEC = datetime(2026, 11, 30, 16, tzinfo=timezone.utc)
JAN = datetime(2026, 12, 31, 16, tzinfo=timezone.utc)
FEB = datetime(2027, 1, 31, 16, tzinfo=timezone.utc)


def _record():
    world, _ = allin_on_flop()
    for uid, nick in enumerate(("A", "B"), 1):
        world.users[nick] = replace(world.users[nick], uid=uid)
    room = world.rooms["r1"]
    world.users["C"] = UserState(uid=3, nickname="C", points=0, room="r1")
    room.users_in_room["C"] = UserStatus.WATCHING
    world, events, err = run(world, SendEmote(origin="C", emote="poker-face"))
    assert err and events == [] and not world.rooms["r1"].hand.emotes
    room = world.rooms["r1"]
    room.seats[2] = seat("C", 20)
    room.users_in_room["C"] = UserStatus.SITTING_OUT
    for nick in ("A", "C", "A"):
        world, events, err = run(world, SendEmote(origin=nick, emote="poker-face"))
        assert not err and any(isinstance(e, Broadcast) and isinstance(e.msg, EmoteShown) for e in events)
    assert world.rooms["r1"].hand.emotes == {1: 2}
    assert world.rooms["r1"].hand.emote_counts == {1: {"poker-face": 2}}
    world, events, err = run(world, RitVote(origin="B", agree=False))
    assert not err and world.rooms["r1"].hand is None
    record = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    _, events, err = run(world, SendEmote(origin="A", emote="poker-face"))
    assert not err and events
    assert {p.uid: p.emotes for p in record.participants} == {1: 2, 2: 0}
    assert {p.uid: p.emote_counts for p in record.participants} == {1: (("poker-face", 2),), 2: ()}
    return record


def test_emote_counts_round_trip_and_old_journal_keeps_total_only():
    batch = Settlement(operation_id="hand", kind="hand", room="r1", created_at=JAN, changes=(), hand=_record())
    raw = _SETTLEMENT.dump_json(batch)
    replayed = _SETTLEMENT.validate_json(raw)
    assert replayed.hand.participants == batch.hand.participants
    legacy = json.loads(raw)
    for p in legacy["hand"]["participants"]:
        del p["emote_counts"]
    restored = _SETTLEMENT.validate_json(json.dumps(legacy))
    assert {p.uid: (p.emotes, p.emote_counts) for p in restored.hand.participants} == {1: (2, ()), 2: (0, ())}


async def _load(sm, since, through=5, position=None):
    async with sm() as db:
        return await load_public_totals(db, since, through, position)


async def _exercise_public_totals(sm):
    async with sm.begin() as db:
        db.add_all(User(id=i, nickname=n, points=100) for i, n in enumerate(("A", "B"), 1))
    writer = OrmPersister(sm)
    base = _record()
    # 最后一手的时间回退到上月，另有一手早期记录没有表情信息。
    for n, end in enumerate((JAN - timedelta(microseconds=1), JAN, FEB - timedelta(microseconds=1),
                             FEB, JAN + timedelta(days=1)), 1):
        record = replace(base, dedupe_key=f"hand{n}", start_time=end - timedelta(minutes=1), end_time=end,
                         button_position=n % 2)
        if n in (2, 3):
            value = None if n == 2 else 0
            record = replace(record, participants=tuple(
                replace(p, emotes=value, emote_counts=()) for p in base.participants
            ))
        async with sm.begin() as db:
            await writer._insert_hand_record(db, record)
            await writer._insert_hand_record(db, record)  # 结算重放不重复新增
    assert await project_stats(sm) == 5
    assert await project_stats(sm) == 5
    async with sm() as db:
        assert (await db.get(HandParticipantDetail, (1, 1))).emotes == 2
        assert (await db.get(PlayerHandStat, (1, 1))).emotes == 2
        assert (await db.get(PlayerHandStat, (2, 1))).emotes is None
        assert (await db.get(PlayerHandStat, (3, 1))).emotes == 0
        counts = (await db.scalars(select(HandEmoteCount).order_by(HandEmoteCount.hand_id))).all()
        assert [(c.hand_id, c.uid, c.emote, c.count) for c in counts] == [
            (h, 1, "poker-face", 2) for h in (1, 4, 5)
        ]
    engine = sm.kw["bind"].sync_engine
    statements = []

    def track(_conn, _cursor, statement, *args):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", track)
    try:
        periods = {key: await _load(sm, key) for key in (None, DEC, JAN, FEB)}
        full_btn = await _load(sm, None, position="BTN/SB")
        assert full_btn[1]["hands"] == 2 and full_btn[2]["hands"] == 3
        assert full_btn[1]["emotes"] == 2 and full_btn[1]["emote_hands"] == 1
        assert all("playerhandstat" not in s for s in statements)
        assert all("handemotecount" not in s for s in statements)
        assert any("monthlytotal" in s for s in statements)
        assert any("positiontotal" in s for s in statements)
        assert (await _load(sm, JAN, 3))[1]["hands"] == 2
        jan_bb = await _load(sm, JAN, position="BB")
        assert jan_bb[1]["hands"] == 2 and jan_bb[2]["hands"] == 1
        assert jan_bb[1]["emotes"] == 2 and jan_bb[1]["emote_hands"] == 2
        assert jan_bb[2]["emote_hands"] == 0
        assert await _load(sm, JAN, position="CO") == {}
        assert (await _load(sm, None, 3, "BB"))[1]["hands"] == 2
        assert not any(any(name in s for name in ("hole_cards", ".combo", "handparticipantdetail", "rivalshare"))
                       for s in statements)
    finally:
        event.remove(engine, "before_cursor_execute", track)
    for key, expected in ((None, (5, 6, 4)), (DEC, (1, 2, 1)), (JAN, (3, 2, 2)), (FEB, (1, 2, 1))):
        assert set(periods[key]) == {1, 2}
        a, b = periods[key][1], periods[key][2]
        assert set(a) == {"uid", *StatCounts.model_fields}
        assert (a["hands"], a["emotes"], a["emote_hands"]) == expected
        assert b["emotes"] == 0 and b["emote_hands"] == expected[2]
        assert a["net"] == -b["net"]
    assert await _load(sm, JAN.astimezone(timezone(timedelta(hours=8)))) == periods[JAN]
    with pytest.raises(ValueError):
        await _load(sm, JAN + timedelta(seconds=1))

    # 模拟升级。月榜构建中保持精确，月游标提交失败时回滚本批，重试无重复。
    async with sm.begin() as db:
        await db.execute(delete(MonthlyTotal))
        (await db.get(StatProgress, 1)).month_pending = 5

    def interrupt(_conn, _cursor, statement, *args):
        if statement.lower().startswith("update statprogress"):
            raise RuntimeError("interrupt monthly cursor")

    event.listen(engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="monthly cursor"):
            await backfill_months(sm)
    finally:
        event.remove(engine, "before_cursor_execute", interrupt)
    async with sm() as db:
        assert await db.scalar(select(MonthlyTotal.uid)) is None
        assert (await db.get(StatProgress, 1)).month_pending == 5
    assert await backfill_months(sm)
    assert await _load(sm, JAN) == periods[JAN]
    while await backfill_months(sm):
        pass
    assert not await backfill_months(sm)
    for key, expected in periods.items():
        assert await _load(sm, key) == expected

    # 清空全部派生结果，从原始牌谱重建。
    async with sm.begin() as db:
        for model in (MonthlyTotal, PositionTotal, ComboTotal, RivalTotal, PlayerHandStat, RivalShare, StatProgress):
            await db.execute(delete(model))
    await project_stats(sm)
    for key, expected in periods.items():
        assert await _load(sm, key) == expected


async def test_public_emotes_and_beijing_calendar_months(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "STATS_BATCH_HANDS", 2)
    engine = make_engine("sqlite+aiosqlite://")
    try:
        await create_all(engine)
        await _exercise_public_totals(make_sessionmaker(engine))
    finally:
        await engine.dispose()
