"""牌谱是事实源。每批在工作线程按维度合并增量，数据库原子地累加计数和推进手号。"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import asyncio
import json

from sqlalchemy import JSON, Integer, bindparam, case, cast, delete, func, literal_column, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ComboTotal, MonthlyTotal, PlayerHandStat, PositionTotal, RivalShare, RivalTotal, StatProgress

RATIOS = ("vpip", "pfr", "three_bet", "fold_to_three_bet", "cbet", "saw_flop", "wtsd", "wsd", "wwsf")
LOCAL_TIME = timezone(timedelta(hours=8))


def day_start(end: datetime) -> int:
    return int(end.astimezone(LOCAL_TIME).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def month_key(end: datetime) -> int:
    local = end.astimezone(LOCAL_TIME)
    return local.year * 100 + local.month


def audit_counts(f: dict) -> dict[str, int]:
    return dict(think_us=f["think_us"], think_samples=f["think_samples"],
                seven_deuce_wins=f["seven_deuce_win"] or 0,
                seven_deuce_hands=int(f["seven_deuce_win"] is not None))


async def read_prefixes(db: AsyncSession, uids: set[int]) -> dict[int, tuple[int, int, int]]:
    # 每个参与者至多取一行，按本批玩家的历史位置累计值恢复曲线起点。
    p = PositionTotal
    rows = await db.execute(
        select(p.uid, func.sum(p.hands), func.sum(p.net), func.sum(p.sd))
        .where(p.daily.is_(False), p.uid.in_(uids)).group_by(p.uid)
    )
    return {uid: (int(n), int(net), int(sd)) for uid, n, net, sd in rows}


def summarize(facts, shares, prefixes, old_day: int, contiguous: bool):
    """按手号向前。每个位置、牌型和对手组合在一批中至多更新两行。"""
    days = {f["hand_id"]: day_start(f["end_time"]) for f in facts}
    day = max(old_day, max(days.values(), default=old_day))
    if day != old_day:
        contiguous = True
    positions = defaultdict(Counter)
    months = defaultdict(Counter)
    combos = defaultdict(Counter)
    pairs = Counter()
    started = day == old_day
    for f in facts:
        uid, net = f["uid"], f["net"]
        sd = net if f["showed"] else 0
        n, prev_net, prev_sd = prefixes.get(uid, (0, 0, 0))
        prefixes[uid] = (n + 1, prev_net + net, prev_sd + sd)
        f.update(ordinal=n + 1, net_through=prev_net + net, sd_through=prev_sd + sd)
        today = days[f["hand_id"]] == day
        if today:
            started = True
        elif started:
            # 系统时钟倒退跨日后，今日手牌不再是全期曲线的一段连续后缀。
            contiguous = False
        counts = dict(hands=1, net=net, won=int(net > 0), sd=sd, bb=f["net_bb"] or 0.0,
                      bb_hands=int(f["net_bb"] is not None), aggressive=f["aggressive"], calls=f["calls"],
                      emotes=f["emotes"] or 0, emote_hands=int(f["emotes"] is not None),
                      **audit_counts(f))
        for name in (*RATIOS, "recorded_vpip"):
            counts[name] = f[name] or 0
            counts[name + "_d"] = int(f[name] is not None)
        months[month_key(f["end_time"]), uid].update(counts)
        for daily in ((False, True) if today else (False,)):
            positions[daily, uid, f["position"] or ""].update(counts)
            if f["combo"]:
                combos[daily, uid, f["combo"]].update(
                    hands=1, net=net, won=int(net > 0), vpip=counts["vpip"], vpip_d=counts["vpip_d"]
                )
    for s in shares:
        key = s["winner"], s["loser"]
        pairs[False, *key] += s["amount"]
        if days[s["hand_id"]] == day:
            pairs[True, *key] += s["amount"]
    return day, contiguous, (
        (PositionTotal, [dict(daily=d, uid=u, position=p, **v) for (d, u, p), v in positions.items()]),
        (ComboTotal, [dict(daily=d, uid=u, combo=c, **v) for (d, u, c), v in combos.items()]),
        (RivalTotal, [dict(daily=d, winner=w, loser=l, amount=a) for (d, w, l), a in pairs.items()]),
        (MonthlyTotal, [dict(month=m, uid=u, **v) for (m, u), v in months.items()]),
    )


async def _write(db: AsyncSession, stmt, rows: list[dict]) -> None:
    if db.get_bind().dialect.name != "postgresql":
        await db.execute(stmt, rows)
        return
    # psycopg 纯 Python 客户端逐行绑定大量计数列会占用事件循环。一次绑定一批，
    # 类型由固定 ORM 表定义提供，所有值（包括 UTC 时间）均为绑定参数。
    table = stmt.table
    payload = await asyncio.to_thread(json.dumps, rows, default=datetime.isoformat, separators=(",", ":"))
    records = func.json_populate_recordset(literal_column(f"NULL::{table.name}"), cast(bindparam("batch"), JSON))
    # 迁移旧库与直接建库的物理列序可能不同，按目标列名显式投影。
    query = select(records.table_valued(*table.c.keys()))
    await db.execute(stmt.from_select(list(table.c), query), {"batch": payload})


def _accumulate(stmt):
    return stmt.on_conflict_do_update(
        index_elements=list(stmt.table.primary_key),
        set_={c.name: c + stmt.excluded[c.name] for c in stmt.table.c if not c.primary_key},
    )


def public_sums():
    """公开累计量的逐手聚合，用于历史回填和升级过渡期。禁止选取底牌、手牌组合和牌力。"""
    f = PlayerHandStat
    return (
        func.count().label("hands"), func.sum(f.net).label("net"),
        func.sum(case((f.showed, f.net), else_=0)).label("sd"),
        func.sum(case((f.net > 0, 1), else_=0)).label("won"),
        func.coalesce(func.sum(f.net_bb), 0.0).label("bb"), func.count(f.net_bb).label("bb_hands"),
        func.sum(f.aggressive).label("aggressive"), func.sum(f.calls).label("calls"),
        *(col for name in ("recorded_vpip", *RATIOS) for col in (
            func.coalesce(func.sum(getattr(f, name)), 0).label(name),
            func.count(getattr(f, name)).label(name + "_d"),
        )),
        func.coalesce(func.sum(f.emotes), 0).label("emotes"), func.count(f.emotes).label("emote_hands"),
        func.sum(f.think_us).label("think_us"), func.sum(f.think_samples).label("think_samples"),
        func.coalesce(func.sum(f.seven_deuce_win), 0).label("seven_deuce_wins"),
        func.count(f.seven_deuce_win).label("seven_deuce_hands"),
    )


async def add_legacy_months(db: AsyncSession, start: int, end: int) -> None:
    """只在数据库里按主键范围合并旧统计。北京时间固定 UTC+8，与正常投影一致。"""
    f = PlayerHandStat
    if db.get_bind().dialect.name == "postgresql":
        insert = pg_insert
        month = func.to_char(func.timezone("UTC", f.end_time) + timedelta(hours=8), "YYYYMM")
    else:
        insert = sqlite_insert
        # SQLite 时间函数会把 59.999999 秒舍入下一分钟，先截到秒，避免月末最后一手串月。
        month = func.strftime("%Y%m", func.substr(f.end_time, 1, 19), "+8 hours")
    key = cast(month, Integer).label("month")
    rows = select(key, f.uid, *public_sums()).where(f.hand_id.between(start, end)).group_by(key, f.uid)
    stmt = insert(MonthlyTotal.__table__).from_select(list(rows.selected_columns.keys()), rows)
    await db.execute(_accumulate(stmt))


async def store_batch(db: AsyncSession, after: int, through: int, facts, shares, summary) -> None:
    """条件更新游标，防止重复提交。统计自身失败时整批回滚，不影响已确认的游戏结算。"""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    day, contiguous, totals = summary
    progress = await db.get(StatProgress, 1, with_for_update=True)
    if (progress.through if progress else 0) != after:
        raise RuntimeError("statistics cursor changed during projection")
    if not progress:
        progress = StatProgress(id=1, day_start=0, through=0, day_contiguous=True)
        db.add(progress)
    # 旧版已有逐手统计，首次回填可直接覆盖相同主键。历史牌谱、审计和资金完全不动。
    if facts:
        table = PlayerHandStat.__table__
        stmt = insert(table)
        await _write(db, stmt.on_conflict_do_update(
            index_elements=list(table.primary_key),
            set_={c.name: stmt.excluded[c.name] for c in table.c if not c.primary_key},
        ), facts)
    if shares:
        await _write(db, insert(RivalShare.__table__).on_conflict_do_nothing(), shares)
    for model, changes in totals:
        table = model.__table__
        if model is not MonthlyTotal and day != progress.day_start:
            await db.execute(delete(table).where(table.c.daily.is_(True)))
        if changes:
            await _write(db, _accumulate(insert(table)), changes)
    progress.day_start, progress.day_contiguous, progress.through = day, contiguous, through
