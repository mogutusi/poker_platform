"""已登录玩家的余额、已入账充值和公开牌桌统计。所有接口都使用加密信封。"""
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, computed_field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.session import SessionStore
from app.db.models import User
from app.db.public_funds import public_balances, public_credits
from app.db.queries import StatsRow, as_utc
from app.db.stat_projection import backfill_percent, rival_shares, stats_snapshot
from app.db.stat_queries import StatCache, load_emote_usage, load_public_matchups, load_public_totals
from app.db.stat_totals import LOCAL_TIME
from app.rest.cpu import run_cpu
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_for_token
from app.rest.stats import POSITION_ORDER, Ratio, Summary, summary_from_counts
from app.shell.journal import BalanceView


class LeaderboardEntry(BaseModel):
    rank: int = 0
    nickname: str
    points: int
    table_points: int = 0
    credit_amount: int = 0
    credit_count: int = 0

    @computed_field
    @property
    def total_points(self) -> int:
        return self.points + self.table_points


class Rival(BaseModel):
    nickname: str
    amount: int  # 两人之间的净额(恒正)


class StatsEntry(BaseModel):
    # 仅用于服务器离线核对。
    rank: int
    nickname: str
    points: int  # 账号当前全局积分(结算后,不含桌上筹码)
    hands: int  # 这段时间打了几手
    net: int  # 这段时间净赢(可负)
    won_hands: int  # 赢钱的手数(net > 0)
    win_rate: float  # won_hands / hands
    vpip: float | None  # 翻牌前自愿入池率;None = 这段时间只有 0110 之前的手,没数据
    bb_per_100: float | None  # 每百手赢多少个大盲;None = 无大盲数据
    most_won_from: Rival | None  # 从谁那儿赢得最多(两人对账净额最大的正方)
    most_lost_to: Rival | None  # 输给谁最多


def _best_matchups(nets):
    # 缓存只保留两个方向的最大净额和并列对手的 UID。改名后仍按当前昵称打破平局。
    best = {}
    for uid, other, net in nets:
        amount = abs(net)
        if not round(amount):
            continue
        key = uid, (1 if net > 0 else -1)
        if key not in best or amount > best[key][0]:
            best[key] = (amount, [other])
        elif amount == best[key][0]:
            best[key][1].append(other)
    return best


def _rival(best, names, uid, sign: int) -> Rival | None:
    match = best.get((uid, sign))
    if match is None:
        return None
    amount, others = match
    nick = min((names[other] for other in others if other in names), default=None)
    return Rival(nickname=nick, amount=round(amount)) if nick is not None else None


def _rank(totals, pairs, users, limit: int) -> list[StatsEntry]:
    # 先按不可变 uid 汇总，再带入当前昵称与余额。改名后缓存和历史对手都仍然有效。
    took = defaultdict(lambda: defaultdict(float))
    for winner, loser, amount in pairs:
        took[winner][loser] += amount
        took[loser][winner] -= amount

    best = _best_matchups((me, other, net) for me, rivals in took.items() for other, net in rivals.items())
    names = {uid: user[0] for uid, user in users.items()}

    order = sorted(totals, key=lambda u: (-totals[u]["net"], -totals[u]["hands"], users[u][0]))
    entries = []
    for rank, uid in enumerate(order[:limit], start=1):
        t = totals[uid]
        entries.append(StatsEntry(
            rank=rank,
            nickname=users[uid][0],
            points=users[uid][1],
            hands=t["hands"],
            net=t["net"],
            won_hands=t["won"],
            win_rate=t["won"] / t["hands"],
            vpip=t["vpip"] / t["vpip_d"] if t["vpip_d"] else None,
            bb_per_100=round(t["bb"] / t["bb_hands"] * 100, 1) if t["bb_hands"] else None,
            most_won_from=_rival(best, names, uid, 1),
            most_lost_to=_rival(best, names, uid, -1),
        ))
    return entries


def compute_stats(rows: Iterable[StatsRow], since: datetime | None) -> list[StatsEntry]:
    # 小样本离线核对入口。
    users = {}
    nets = defaultdict(dict)
    totals = defaultdict(Counter)
    for r in rows:
        if since is not None and r.end_time < since:
            continue
        users[r.nickname] = (r.nickname, r.points)
        nets[r.hand_id][r.nickname] = r.net
        totals[r.nickname].update(
            hands=1, net=r.net, won=int(r.net > 0),
            vpip=int(bool(r.vpip)), vpip_d=int(r.vpip is not None),
            bb=r.net / r.big_blind if r.big_blind else 0, bb_hands=int(bool(r.big_blind)),
        )
    pairs = (share for hand in nets.values() for share in rival_shares(hand))
    return _rank(totals, pairs, users, len(users))


def _read_limit(params: dict) -> int:
    if type(params.get("full", False)) is not bool or ("full" in params and "limit" in params):
        raise HTTPException(400, "bad limit")
    if params.get("full"):
        return gameconfig.LEADERBOARD_MAX_LIMIT
    value = params.get("limit", gameconfig.LEADERBOARD_DEFAULT_LIMIT)
    if type(value) is not int or not 1 <= value <= gameconfig.LEADERBOARD_MAX_LIMIT:
        raise HTTPException(400, "bad limit")
    return value


@dataclass(frozen=True)
class Period:
    period: str
    current_month: str
    month: str | None = None
    start: datetime | None = None
    end: datetime | None = None

    def response(self) -> dict:
        return dict(period=self.period, current_month=self.current_month, month=self.month)


def _period(params: dict, now: float) -> Period:
    current = datetime.fromtimestamp(now, LOCAL_TIME).strftime("%Y-%m")
    period = params.get("period", "all")
    if period == "all" and "month" not in params:
        return Period("all", current)
    month = params.get("month", current)
    if (period != "month" or not isinstance(month, str)
            or not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month)
            or not "1970-01" <= month <= current):
        raise HTTPException(400, "bad ranking period")
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=LOCAL_TIME)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return Period("month", current, month, start.astimezone(timezone.utc), end.astimezone(timezone.utc))


# 只允许明确属于公开牌桌表现的字段。将来个人页增加私牌指标时不能自动带到排行榜。
class TableEntry(BaseModel):
    rank: int | None = None
    nickname: str
    summary: Summary
    bb_hands: int
    aggressive: int
    calls: int
    emotes: int
    emote_hands: int
    emotes_per_hand: float | None
    avg_think_seconds: float | None
    think_samples: int
    seven_deuce_wins: int | None
    most_won_from: Rival | None
    most_lost_to: Rival | None


_PUBLIC_RATIOS = ("vpip", "pfr", "three_bet", "fold_to_three_bet", "cbet", "saw_flop", "wtsd", "wsd", "wwsf")
_RATIO_COUNTS = {f"{name}_{part}": (name, part) for name in _PUBLIC_RATIOS for part in ("made", "chances")}
_RIVAL_METRICS = ("most_won_from", "most_lost_to")
_TABLE_METRICS = frozenset({
    "net", "hands", "won_hands", "bb_per_100", "bb_hands", "win_rate", "showdown_net", "non_showdown_net",
    *_PUBLIC_RATIOS, *_RATIO_COUNTS, *_RIVAL_METRICS,
    "af", "aggressive", "calls", "emotes", "emote_hands", "emotes_per_hand", "avg_think_seconds", "seven_deuce_wins",
})
_BALANCE_METRICS = frozenset({"total_points", "points", "table_points", "credit_amount", "credit_count"})
_COMMON = {"period", "month", "limit"}


def _ordering(params: dict, *, table: bool) -> tuple[str, str]:
    metric = params.get("metric", "net" if table else "total_points")
    order = params.get("order", "desc")
    metrics = _TABLE_METRICS if table else _BALANCE_METRICS
    if (not isinstance(metric, str) or metric not in metrics or order not in ("asc", "desc")
            or params.keys() - _COMMON - {"metric", "order", "full"} - ({"report_progress", "position"} if table else set())
            or type(params.get("report_progress", False)) is not bool):
        raise HTTPException(400, "bad ranking option")
    return metric, order


def _emote_filter(params: dict) -> str | None:
    if (params["emote_usage"] is not True
            or params.keys() - {"period", "month", "position", "emote_usage", "nickname", "report_progress"}
            or type(params.get("report_progress", False)) is not bool):
        raise HTTPException(400, "bad emote usage option")
    nickname = params.get("nickname")
    if "nickname" in params and (
        not isinstance(nickname, str) or not nickname.strip() or len(nickname) > 50 or "\x00" in nickname
    ):
        raise HTTPException(400, "bad nickname")
    return nickname


def _score(row: TableEntry | LeaderboardEntry, metric: str):
    if isinstance(row, TableEntry):
        if metric in _RIVAL_METRICS:
            rival = getattr(row, metric)
            return rival.amount if rival else None
        if metric in _RATIO_COUNTS:
            name, part = _RATIO_COUNTS[metric]
            ratio = getattr(row.summary, name)
            # 从没遇到这个场景时，可以按 0 次机会排，但没有达成次数的可比样本。
            return ratio.chances if part == "chances" else (ratio.made if ratio.chances else None)
        if metric in Summary.model_fields:
            value = getattr(row.summary, metric)
            return value.pct if isinstance(value, Ratio) else value
        if metric == "emotes" and not row.emote_hands:
            return None
    return getattr(row, metric)


def _ranked(rows, metric: str, order: str, limit: int) -> list[dict]:
    # 先对所有玩家排，再截取结果。同值并列如 1、1、3，缺数据留空并且始终放在末尾。
    scored = [(_score(row, metric), row) for row in rows]
    direction = 1 if order == "asc" else -1
    scored.sort(key=lambda item: (item[0] is None, direction * (item[0] or 0), item[1].nickname))
    out = []
    rank = None
    previous = None
    for i, (value, row) in enumerate(scored[:limit], start=1):
        if value is not None and value != previous:
            rank = i
        previous = value
        out.append({**row.model_dump(), "rank": rank if value is not None else None})
    return out


async def _load_standings(db, start, through, end, position):
    totals = await load_public_totals(db, start, through, position)
    if not totals:
        return totals, {}
    nets = await load_public_matchups(db, through, start, end, position)
    return totals, await run_cpu(_best_matchups, nets)


def _table_entries(totals, names, best):
    for uid, t in totals.items():
        if uid not in names or not t["hands"]:
            continue
        measured = t["emote_hands"]
        samples = t["think_samples"]
        yield TableEntry(
            nickname=names[uid], summary=summary_from_counts(t),
            bb_hands=t["bb_hands"], aggressive=t["aggressive"], calls=t["calls"],
            emotes=t["emotes"], emote_hands=measured,
            emotes_per_hand=t["emotes"] / measured if measured else None,
            avg_think_seconds=t["think_us"] / (samples * 1_000_000) if samples else None,
            think_samples=samples,
            seven_deuce_wins=t["seven_deuce_wins"] if t["seven_deuce_hands"] else None,
            most_won_from=_rival(best, names, uid, 1),
            most_lost_to=_rival(best, names, uid, -1),
        )


def _table_response(token, context, period, totals, names, best, metric, order, limit, position):
    rows = list(_table_entries(totals, names, best))
    return seal_for_token(token, context, dict(
        **period.response(), metric=metric, order=order, position=position,
        entries=_ranked(rows, metric, order, limit), truncated=len(rows) > limit,
    ))


def _balance_response(token, context, period, rows, projected, metric, order, limit):
    balances = []
    for uid, nickname, points, table, amount, count in rows:
        if uid in projected:
            points, table = projected[uid].points, projected[uid].table
        balances.append(LeaderboardEntry(nickname=nickname, points=points, table_points=table,
                                          credit_amount=amount, credit_count=count))
    return seal_for_token(token, context, dict(
        **period.response(), metric=metric, order=order,
        total_points=sum(row.total_points for row in balances),
        entries=_ranked(balances, metric, order, limit), truncated=len(balances) > limit,
    ))


def make_leaderboard_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession] | None],
    session_store: SessionStore,
    now: Callable[[], float] = time.time,
    views: dict[int, BalanceView] | None = None,
) -> APIRouter:
    router = APIRouter()
    cache = StatCache(_load_standings, capacity=8)

    @router.post("/leaderboard", response_model=SecureResponse)
    async def get_leaderboard(req: SecureRequest) -> SecureResponse:
        at = now()
        session, context, params = open_request(session_store, req, at, "/leaderboard")
        metric, order = _ordering(params, table=False)
        period = _period(params, at)
        limit = _read_limit(params)
        sm = get_sessionmaker()
        assert sm is not None
        projected = dict(views or {})
        async with sm() as db:
            rows = await public_balances(db, period.start, period.end)
        return await run_cpu(_balance_response, session.token, context, period, rows, projected, metric, order, limit)

    @router.post("/leaderboard/credits", response_model=SecureResponse)
    async def get_credits(req: SecureRequest) -> SecureResponse:
        at = now()
        session, context, params = open_request(session_store, req, at, "/leaderboard/credits")
        period = _period(params, at)
        limit = _read_limit(params)
        before = params.get("before")
        if (params.keys() - _COMMON - {"before"}
                or ("before" in params and (type(before) is not int or not 1 <= before <= 2_147_483_647))):
            raise HTTPException(400, "bad cursor")
        sm = get_sessionmaker()
        assert sm is not None
        async with sm() as db:
            rows = await public_credits(db, trial=gameconfig.OPERATION_MODE == "trial", before=before,
                                        limit=limit, start=period.start, end=period.end)
        entries = [dict(id=i, nickname=n, amount=amount, kind=kind, created_at=as_utc(created).isoformat())
                   for i, n, amount, kind, created in rows[:limit]]
        return await run_cpu(seal_for_token, session.token, context, dict(
            **period.response(), entries=entries, next_before=entries[-1]["id"] if len(rows) > limit else None,
        ))

    @router.post("/leaderboard/stats", response_model=SecureResponse)
    async def get_standings(req: SecureRequest) -> SecureResponse:
        at = now()
        session, context, params = open_request(session_store, req, at, "/leaderboard/stats")
        position = params.get("position")
        if "position" in params and position not in POSITION_ORDER:
            raise HTTPException(400, "bad position")
        period = _period(params, at)
        if "emote_usage" in params:
            nickname = _emote_filter(params)
        else:
            metric, order = _ordering(params, table=True)
            limit = _read_limit(params)
        sm = get_sessionmaker()
        assert sm is not None
        progress = backfill_percent(sm)
        if params.get("report_progress") and progress is not None:
            return seal_for_token(session.token, context, {"backfill_percent": progress})
        if "emote_usage" in params:
            async with stats_snapshot(sm) as through, sm() as db:
                entries = await load_emote_usage(db, through, period.start, period.end, position, nickname)
            return await run_cpu(seal_for_token, session.token, context, dict(
                **period.response(), position=position, entries=entries,
            ))
        totals, best = await cache.get(sm, period.start, period.end, position)
        # 筛选位置时，对手可以不在榜上。只查展示名，不读取账户、私牌或牌型信息。
        uids = set(totals).union(other for _, others in best.values() for other in others)
        async with sm() as db:
            names = dict((await db.execute(select(User.id, User.nickname).where(User.id.in_(uids)))).all())
        return await run_cpu(_table_response, session.token, context, period, totals, names, best, metric, order, limit, position)

    return router
