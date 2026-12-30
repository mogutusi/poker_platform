"""统计查询仅返回分组计数、有限个曲线采样点和最近牌谱。"""

from collections import OrderedDict
from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy import and_, case, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app import gameconfig
from app.db.models import HandAudit, HandDetail, HandEmoteCount, HandParticipantDetail, HandRecord, PlayerHandStat as F, RivalShare, User
from app.db.models import ComboTotal, MonthlyTotal, PositionTotal, RivalTotal, StatCounts, StatProgress
from app.db.queries import public_second_board
from app.db.stat_projection import RATIOS, stats_snapshot, valid_hole
from app.db.stat_totals import LOCAL_TIME, month_key, public_sums


class StatCache:
    """每个路由独立的有界缓存。只缓存与 uid 和已结算手牌有关的数据，昵称、余额和权限实时读取。"""

    def __init__(self, load, capacity: int):
        self.load = load
        self.capacity = capacity
        self.data = OrderedDict()

    async def get(self, sm, since: datetime | None, *args):
        async with stats_snapshot(sm) as through:
            key = (sm, since, *args)
            hit = self.data.get(key)
            if hit is not None and hit[0] == through:
                self.data.move_to_end(key)
                return hit[1]
            async with sm() as db:
                data = await self.load(db, since, through, *args)
            self.data[key] = through, data
            self.data.move_to_end(key)
            if len(self.data) > self.capacity:
                self.data.popitem(last=False)
            return data


def _where(since: datetime | None, through: int) -> list:
    # SQLite 用 UTC 墙值，PostgreSQL 用 timestamptz。所有查询都固定同一截止手号。
    filters = [F.hand_id <= through]
    if since is not None:
        filters.append(F.end_time >= since)
    return filters


def _base_columns():
    return (
        func.count().label("hands"),
        func.sum(F.net).label("net"),
        func.sum(case((F.net > 0, 1), else_=0)).label("won"),
        func.coalesce(func.sum(F.net_bb), 0.0).label("bb"),
        func.count(F.net_bb).label("bb_hands"),
    )


def _ratio_columns(name, column):
    return (
        func.coalesce(func.sum(column), 0).label(name),
        func.count(column).label(name + "_d"),
    )


def _period(progress: StatProgress | None, since: datetime | None, through: int) -> bool | None:
    """全期、最近结算日使用累计量。其他时区或任意时间点保持按原始区间精确过滤。"""
    if not progress or progress.through != through:
        return None
    if since is None:
        return False
    if progress.day_contiguous and since.timestamp() == progress.day_start:
        return True
    return None


async def load_emote_usage(
    db: AsyncSession, through: int, start: datetime | None, end: datetime | None,
    position: str | None, nickname: str | None,
) -> list[dict]:
    # 全期查询只扫描有使用记录的行。按月或位置过滤时，与牌桌榜使用同一手号、玩家和结算时间。
    e = HandEmoteCount
    query = select(e.emote, func.sum(e.count)).where(e.hand_id <= through)
    if nickname is not None:
        # 昵称可变。未命中时结果为空，不能回退到全员统计。
        query = query.join(User, User.id == e.uid).where(User.nickname == nickname)
    if start is not None or position is not None:
        query = query.join(F, and_(F.hand_id == e.hand_id, F.uid == e.uid))
        if start is not None:
            assert end is not None
            query = query.where(F.end_time >= start, F.end_time < end)
        if position is not None:
            query = query.where(F.position == position)
    rows = (await db.execute(query.group_by(e.emote))).all()
    # ID 同值排序不依赖部署数据库的地区排序规则。
    return [dict(emote=emote, count=count) for emote, count in sorted(rows, key=lambda r: (-r[1], r[0]))]


async def load_public_totals(
    db: AsyncSession, since: datetime | None, through: int, position: str | None = None,
) -> dict[int, dict]:
    """按 UID 合计公开指标。None 为全期，带时区的月初零点限定单个北京时间自然月。"""
    progress = (await db.execute(
        select(StatProgress.through, StatProgress.month_pending).where(StatProgress.id == 1)
    )).one_or_none()
    current = progress is not None and progress.through == through
    start = None
    if since is not None:
        if since.utcoffset() is None:
            raise ValueError("month must be timezone-aware")
        start = since.astimezone(LOCAL_TIME)
        if start.day != 1 or start.time() != datetime.min.time():
            raise ValueError("expected the beginning of a Beijing calendar month")
    names = tuple(StatCounts.model_fields)
    if start is None and current:
        p = PositionTotal
        query = select(p.uid, *(func.sum(getattr(p, name)).label(name) for name in names)).where(
            p.daily.is_(False)
        ).group_by(p.uid)
        if position is not None:
            query = query.where(p.position == position)
    elif start is not None and position is None and current and not progress.month_pending:
        m = MonthlyTotal
        query = select(m.uid, *(getattr(m, name) for name in names)).where(m.month == month_key(start))
    else:
        # 月度位置榜按结算时间索引限定范围。旧库未回填完或指定较早截止手号时也按逐手数据汇总。
        filters = [F.hand_id <= through]
        if position is not None:
            filters.append(F.position == position)
        if start is not None:
            stop = start.replace(year=start.year + int(start.month == 12), month=start.month % 12 + 1)
            filters.extend((F.end_time >= start.astimezone(timezone.utc), F.end_time < stop.astimezone(timezone.utc)))
        query = select(F.uid, *public_sums()).where(*filters).group_by(F.uid)
    rows = (await db.execute(query)).mappings()
    # PostgreSQL 的 SUM(bigint) 是 Decimal，向 REST 提供精确整数。
    return {r["uid"]: {name: float(v) if name == "bb" else int(v) for name, v in r.items()} for r in rows}


async def load_public_matchups(
    db: AsyncSession, through: int, start: datetime | None, end: datetime | None, position: str | None,
):
    """每对玩家的双向净额。位置筛选只约束当前行的玩家，不能同时筛掉对手。"""
    cumulative = (start is None and position is None
                  and _period(await db.get(StatProgress, 1), None, through) is False)
    r = RivalTotal if cumulative else RivalShare

    def side(uid, other, delta):
        query = select(uid.label("uid"), other.label("other"), delta.label("delta"))
        if cumulative:
            return query.where(r.daily.is_(False))
        query = query.where(r.hand_id <= through)
        if start is not None or position is not None:
            query = query.join(F, and_(F.hand_id == r.hand_id, F.uid == uid))
        if start is not None:
            assert end is not None
            query = query.where(F.end_time >= start, F.end_time < end)
        if position is not None:
            query = query.where(F.position == position)
        return query

    deltas = union_all(side(r.winner, r.loser, r.amount), side(r.loser, r.winner, -r.amount)).subquery()
    return (await db.execute(
        select(deltas.c.uid, deltas.c.other, func.sum(deltas.c.delta))
        .group_by(deltas.c.uid, deltas.c.other)
    )).all()


async def load_rank_totals(db: AsyncSession, since: datetime | None, through: int):
    period = _period(await db.get(StatProgress, 1), since, through)
    if period is not None:
        p, r = PositionTotal, RivalTotal
        rows = (await db.execute(
            select(p.uid, *(func.sum(getattr(p, k)).label(k) for k in ("hands", "net", "won", "bb", "bb_hands")),
                   func.sum(p.recorded_vpip).label("vpip"), func.sum(p.recorded_vpip_d).label("vpip_d"))
            .where(p.daily == period).group_by(p.uid)
        )).mappings().all()
        pairs = (await db.execute(select(r.winner, r.loser, r.amount).where(r.daily == period))).all()
        return {row["uid"]: row for row in rows}, pairs
    filters = _where(since, through)
    rows = (await db.execute(
        select(F.uid, *_base_columns(), *_ratio_columns("vpip", F.recorded_vpip))
        .where(*filters).group_by(F.uid)
    )).mappings().all()
    # 一条分摊只连接赢家对应的一行，以免同手其他玩家造成重复求和。
    r = RivalShare
    pairs = (await db.execute(
        select(r.winner, r.loser, func.sum(r.amount))
        .join(F, and_(F.hand_id == r.hand_id, F.uid == r.winner))
        .where(*filters).group_by(r.winner, r.loser)
    )).all()
    return {row["uid"]: row for row in rows}, pairs


async def load_rank_users(sm, uids):
    if not uids:
        return {}
    async with sm() as db:
        rows = await db.execute(select(User.id, User.nickname, User.points).where(User.id.in_(uids)))
        return {uid: (nick, points) for uid, nick, points in rows}


def graph_indices(hands: int) -> list[int]:
    # 按第几手采样，保留首末两点。SQL 的 row_number 从 1 起。
    points = gameconfig.STATS_GRAPH_POINTS
    if hands <= points:
        return list(range(1, hands + 1))
    step = hands / points
    return [1 + int(i * step) for i in range(points - 1)] + [hands]


class RecentHandRow(NamedTuple):
    hand_id: int
    end_time: datetime
    net: int
    showed: bool
    position: str | None
    combo: str | None
    hole_cards: str | None
    board: str | None
    final_pot: int
    second_board: str


async def _recent(db: AsyncSession, filters, order, pending: int):
    d = HandParticipantDetail
    hole = func.coalesce(F.hole_cards, d.hole_cards) if pending else F.hole_cards
    query = (
        select(F.hand_id, F.end_time, F.net, F.showed, F.position, F.combo, hole.label("hole_cards"), HandDetail.board,
               HandRecord.final_pot, HandAudit.settlement)
        .join(HandRecord, HandRecord.id == F.hand_id)
        .outerjoin(HandDetail, HandDetail.hand_id == F.hand_id)
        .outerjoin(HandAudit, HandAudit.hand_id == F.hand_id)
        .where(*filters).order_by(order.desc()).limit(gameconfig.STATS_RECENT_LIMIT)
    )
    if pending:
        # 只有旧库尚未补齐时才回查。新手牌及已处理区间直接读本人统计行。
        query = query.outerjoin(d, and_(F.hand_id <= pending, d.hand_id == F.hand_id,
                                        d.uid == F.uid, valid_hole(d.hole_cards)))
    # 审计原文不进入统计缓存或响应。
    return [
        RecentHandRow(*row[:-1], public_second_board(row.board, row.settlement))
        for row in await db.execute(query)
    ]


async def _cumulative(db: AsyncSession, uid: int, daily: bool, pending: int):
    p, c = PositionTotal, ComboTotal
    rows = (await db.execute(
        select(p.__table__).where(p.uid == uid, p.daily == daily)
    )).mappings().all()
    positions = []
    for row in rows:
        values = {k: v for k, v in row.items() if k not in ("uid", "daily")}
        values["position"] = values["position"] or None
        positions.append(values)
    count = sum(r["hands"] for r in positions)
    if not count:
        return [], [], [], []
    combos = (await db.execute(
        select(c.combo, c.hands, c.net, c.won, c.vpip, c.vpip_d)
        .where(c.uid == uid, c.daily == daily).order_by(c.combo)
    )).mappings().all()

    # 今日是全期曲线的连续后缀。按序号点查采样点，只需扣一次起始偏移。
    offset = net = sd = 0
    if daily:
        n, full_net, full_sd = (await db.execute(
            select(func.sum(p.hands), func.sum(p.net), func.sum(p.sd))
            .where(p.uid == uid, p.daily.is_(False))
        )).one()
        offset = int(n) - count
        net = int(full_net) - sum(r["net"] for r in positions)
        sd = int(full_sd) - sum(r["sd"] for r in positions)
    indices = [i + offset for i in graph_indices(count)]
    points = (await db.execute(
        select(F.ordinal, F.net_through, F.sd_through)
        .where(F.uid == uid, F.ordinal.in_(indices)).order_by(F.ordinal)
    )).all()
    graph = [(n - offset, total - net, showdown - sd) for n, total, showdown in points]
    recent = await _recent(db, [F.uid == uid, F.ordinal > offset], F.ordinal, pending)
    return positions, combos, graph, recent


async def load_player_totals(db: AsyncSession, since: datetime | None, through: int, uid: int):
    progress = await db.get(StatProgress, 1)
    period = _period(progress, since, through)
    pending = progress.hole_cards_pending if progress else 0
    if period is not None:
        return await _cumulative(db, uid, period, pending)
    filters = [F.uid == uid, *_where(since, through)]
    sd = case((F.showed, F.net), else_=0)
    rates = [col for name in RATIOS for col in _ratio_columns(name, getattr(F, name))]
    positions = (await db.execute(
        select(F.position, *_base_columns(), *rates, func.sum(sd).label("sd"),
               func.coalesce(func.sum(F.emotes), 0).label("emotes"), func.count(F.emotes).label("emote_hands"),
               func.sum(F.aggressive).label("aggressive"), func.sum(F.calls).label("calls"))
        .where(*filters).group_by(F.position)
    )).mappings().all()
    count = sum(row["hands"] for row in positions)
    if not count:
        return [], [], [], []

    combos = (await db.execute(
        select(F.combo, func.count().label("hands"), func.sum(F.net).label("net"),
               func.sum(case((F.net > 0, 1), else_=0)).label("won"), *_ratio_columns("vpip", F.vpip))
        .where(*filters, F.combo.is_not(None)).group_by(F.combo).order_by(F.combo)
    )).mappings().all()

    # 先求整段累计值，再在外层采样。不传给客户端完整流水，也不为全部历史构造 GraphPoint。
    cumulative = (
        select(
            func.row_number().over(order_by=F.hand_id).label("n"),
            func.sum(F.net).over(order_by=F.hand_id).label("net"),
            func.sum(sd).over(order_by=F.hand_id).label("sd"),
        )
        .where(*filters).subquery()
    )
    graph = (await db.execute(
        select(cumulative).where(cumulative.c.n.in_(graph_indices(count))).order_by(cumulative.c.n)
    )).all()
    recent = await _recent(db, filters, F.hand_id, pending)
    return positions, combos, graph, recent
