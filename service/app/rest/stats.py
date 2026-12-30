# REST 个人统计(0111)。POST /stats/me → 只看**自己**的数据(信封里的会话就是「我」)。
#
# 像 GG 的 PokerCraft:VPIP / PFR / 3-Bet / Fold to 3-Bet / C-Bet / WTSD / W$SD / WWSF / AF、按位置的战绩、
# 起手牌 13×13 热力图、盈亏曲线(含摊牌 / 非摊牌两条线)、最近手牌。
#
# 为什么只给自己:热力图和最近手牌带**底牌**,别人的底牌不能给(core.md 不变量 3)。
# 每手每人的机会计数由 stat_projection 增量记录，按时间和位置在数据库汇总。
# 0110 之前的手没有明细、0111 之前的手没有动作流水:相应的比率只用有数据的手当分母,没有就给 null。
#
# 走加密信封:内层参数 `{since?: epoch 秒}`,响应见 PlayerStats。

import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.session import SessionStore
from app.db.queries import PlayerHandRow, as_utc
from app.db.stat_projection import RATIOS, backfill_percent, combo_of, opportunities, position_names
from app.db.stat_queries import RecentHandRow, StatCache, graph_indices, load_player_totals
from app.rest.cpu import run_cpu
from app.rest.secure import RequestContext, SecureRequest, SecureResponse, open_request, seal_for_token

POSITION_ORDER = ["BTN", "BTN/SB", "SB", "BB", "UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO"]


class Ratio(BaseModel):
    made: int  # 做了几次
    chances: int  # 有几次机会(分母)
    pct: float | None  # made / chances;没机会时 None


def _ratio(made: int, chances: int) -> Ratio:
    return Ratio(made=made, chances=chances, pct=(made / chances if chances else None))


class Summary(BaseModel):
    hands: int
    net: int
    bb_per_100: float | None
    won_hands: int
    win_rate: float | None
    vpip: Ratio
    pfr: Ratio
    three_bet: Ratio
    fold_to_three_bet: Ratio
    cbet: Ratio
    saw_flop: Ratio
    wtsd: Ratio  # Went To ShowDown:看到翻牌后打到摊牌
    wsd: Ratio  # W$SD:摊牌时赢
    wwsf: Ratio  # Won When Saw Flop
    af: float | None  # 翻牌后 (bet + raise) / call
    showdown_net: int  # 摊牌赢的(蓝线)
    non_showdown_net: int  # 没摊牌赢的(红线)


class PositionRow(BaseModel):
    position: str
    hands: int
    net: int
    bb_per_100: float | None
    vpip: float | None


class ComboCell(BaseModel):
    combo: str  # "AKs" / "AKo" / "AA"
    hands: int
    net: int
    won: int
    vpip: int  # 自愿入池了几手
    vpip_chances: int  # 有入池记录的手数，缺失明细不能充当一次没入池


class GraphPoint(BaseModel):
    n: int  # 第几手
    net: int  # 累计盈亏
    sd: int  # 累计摊牌盈亏
    nsd: int  # 累计非摊牌盈亏


class RecentHand(BaseModel):
    id: int
    end_time: datetime
    hole_cards: list[str] | None
    board: list[str]
    second_board: list[str]
    net: int
    pot: int
    combo: str | None
    position: str | None
    showed: bool


class PlayerStats(BaseModel):
    nickname: str
    summary: Summary
    positions: list[PositionRow]
    combos: list[ComboCell]
    graph: list[GraphPoint]
    recent: list[RecentHand]


def _split(s: str | None) -> list[str]:
    return [s[i : i + 2] for i in range(0, len(s), 2)] if s else []


def summary_from_counts(c) -> Summary:
    """个人页和月榜共用的牌桌统计。只使用行动计数和公开结算值，不传底牌或牌型。"""
    return Summary(
        hands=c["hands"], net=c["net"], won_hands=c["won"],
        bb_per_100=c["bb"] / c["bb_hands"] * 100 if c["bb_hands"] else None,
        win_rate=c["won"] / c["hands"] if c["hands"] else None,
        af=c["aggressive"] / c["calls"] if c["calls"] else None,
        showdown_net=c["sd"], non_showdown_net=c["net"] - c["sd"],
        **{name: _ratio(c[name], c[name + "_d"]) for name in RATIOS},
    )


def _player_stats(nickname, positions, combos, graph, recent) -> PlayerStats:
    # 先加各位置的实际次数和机会次数，最后只做一次除法。缺位置的旧手仍计入总盈亏。
    c = Counter()
    by_position = []
    for row in positions:
        pos = row["position"]
        c.update({k: v for k, v in row.items() if k != "position"})
        if pos:
            by_position.append(PositionRow(
                position=pos, hands=row["hands"], net=row["net"],
                bb_per_100=round(row["bb"] / row["bb_hands"] * 100, 1) if row["bb_hands"] else None,
                vpip=row["vpip"] / row["vpip_d"] if row["vpip_d"] else None,
            ))
    by_position.sort(key=lambda r: POSITION_ORDER.index(r.position) if r.position in POSITION_ORDER else 99)
    summary = summary_from_counts(c)
    return PlayerStats(
        nickname=nickname, summary=summary, positions=by_position,
        combos=[ComboCell(combo=r["combo"], hands=r["hands"], net=r["net"], won=r["won"],
                          vpip=r["vpip"], vpip_chances=r["vpip_d"]) for r in combos],
        graph=[GraphPoint(n=n, net=net, sd=sd, nsd=net - sd) for n, net, sd in graph],
        recent=[
            RecentHand(
                id=r.hand_id, end_time=as_utc(r.end_time), net=r.net, showed=r.showed, position=r.position,
                combo=r.combo, hole_cards=_split(r.hole_cards) or None, board=_split(r.board),
                second_board=_split(r.second_board), pot=r.final_pot,
            )
            for r in recent
        ],
    )


def compute_player_stats(nickname: str, uid: int, rows: list[PlayerHandRow], since: datetime | None) -> PlayerStats:
    # 离线小样本核对，和 SQL 聚合共用逐手机会判定和响应组装。HTTP 请求不走全量计算。
    rows = [r for r in rows if since is None or r.end_time >= since]
    positions, combos = defaultdict(Counter), defaultdict(Counter)
    graph, recent = [], []
    samples = set(graph_indices(len(rows)))
    recent_start = len(rows) - gameconfig.STATS_RECENT_LIMIT
    net = sd = 0
    for n, r in enumerate(rows, start=1):
        rates = opportunities(uid, json.loads(r.actions) if r.actions else None, r.board, r.net > 0,
                              bool(r.showed), r.vpip)
        pos = position_names(list(r.seats), r.button_position).get(r.seat_position) if r.button_position is not None else None
        combo = combo_of(r.hole_cards) if r.hole_cards and len(r.hole_cards) == 4 else None
        counts = dict(hands=1, net=r.net, won=int(r.net > 0))
        for k in RATIOS:
            counts[k], counts[k + "_d"] = rates[k] or 0, int(rates[k] is not None)
        if combo:
            combos[combo].update(counts)
        positions[pos].update(counts)
        positions[pos].update(
            bb=r.net / r.big_blind if r.big_blind else 0.0, bb_hands=int(bool(r.big_blind)),
            sd=r.net if r.showed else 0, aggressive=rates["aggressive"], calls=rates["calls"],
        )
        net += r.net
        sd += r.net if r.showed else 0
        if n in samples:
            graph.append((n, net, sd))
        if n > recent_start:
            recent.append(RecentHandRow(r.hand_id, r.end_time, r.net, bool(r.showed), pos, combo,
                                        r.hole_cards, r.board, r.final_pot, r.second_board))
    return _player_stats(
        nickname,
        [dict(position=p, **v) for p, v in positions.items()],
        [dict(combo=k, **v) for k, v in sorted(combos.items())],
        graph, reversed(recent),
    )


def _response(token: bytes, context: RequestContext, nickname: str, data) -> SecureResponse:
    stats = _player_stats(nickname, *data)
    return seal_for_token(token, context, stats.model_dump(mode="json"))


def make_stats_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession] | None],
    session_store: SessionStore,
    now: Callable[[], float] = time.time,
) -> APIRouter:
    router = APIRouter()
    cache = StatCache(load_player_totals, capacity=32)

    @router.post("/stats/me", response_model=SecureResponse)
    async def get_my_stats(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(session_store, req, now(), "/stats/me")
        # 缓存和 SQL 始终用已认证的 UID。拒绝旧客户端的选人参数，包括同名与管理员请求。
        if params.keys() & {"user", "uid", "name", "nickname"}:
            raise HTTPException(status_code=403, detail="stats are private")
        if params.keys() - {"since", "report_progress"} or not isinstance(params.get("report_progress", False), bool):
            raise HTTPException(status_code=400, detail="bad request")
        raw = params.get("since")
        since = None
        if raw is not None:
            if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
                raise HTTPException(status_code=400, detail="bad request")
            try:
                since = datetime.fromtimestamp(raw, tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                raise HTTPException(status_code=400, detail="bad request") from None
        sessionmaker = get_sessionmaker()
        assert sessionmaker is not None, "stats 路由须在 DevShell.setup() 后挂载"
        progress = backfill_percent(sessionmaker)
        if params.get("report_progress") is True and progress is not None:
            return seal_for_token(session.token, context, {"backfill_percent": progress})
        data = await cache.get(sessionmaker, since, session.uid)
        return await run_cpu(_response, session.token, context, session.nickname, data)

    return router
