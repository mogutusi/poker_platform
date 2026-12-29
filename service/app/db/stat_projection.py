"""按已提交的手牌顺序增量生成统计。写入故障只影响统计，重试从上一整批继续。"""

import asyncio
import json
from collections import defaultdict
from contextlib import asynccontextmanager
import logging
import re
from weakref import WeakKeyDictionary

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.core.room_limits import MAX_SEATS, MIN_SEATS
from app.db.models import (
    HandActionLog,
    HandAudit,
    HandDetail,
    HandParticipant,
    HandParticipantDetail,
    HandRecord,
    PlayerHandStat,
    StatProgress,
)
from app.db.queries import as_utc
from app.db.stat_audit import AuditStats, backfill_audit
from app.db.stat_totals import RATIOS, add_legacy_months, read_prefixes, store_batch, summarize

RANKS = "AKQJT98765432"
_HOLE_PATTERN = f"^[{RANKS}][cdhs][{RANKS}][cdhs]$"
MIDDLE = {
    0: [],
    1: ["UTG"],
    2: ["UTG", "CO"],
    3: ["UTG", "HJ", "CO"],
    4: ["UTG", "LJ", "HJ", "CO"],
    5: ["UTG", "UTG+1", "LJ", "HJ", "CO"],
    6: ["UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO"],
}


def position_names(seats: list[int], button: int, max_seats: int = MAX_SEATS) -> dict[int, str]:
    # 与前端 utils/positions.ts 一致。两人局庄位即小盲。
    if not MIN_SEATS <= len(seats) <= MAX_SEATS:
        return {}
    size = max(max_seats, max(seats) + 1)
    order = sorted(seats, key=lambda s: (s - button) % size)
    if len(order) == 2:
        return {order[0]: "BTN/SB", order[1]: "BB"}
    out = {order[0]: "BTN", order[1]: "SB", order[2]: "BB"}
    middle = MIDDLE[len(order) - 3]
    for i, seat in enumerate(order[3:]):
        out[seat] = middle[i]
    return out


def combo_of(hole: str) -> str:
    # "AsKd" → "AKo"，"AhKh" → "AKs"，"7c7d" → "77"
    r1, s1, r2, s2 = hole
    if RANKS.index(r1) > RANKS.index(r2):
        r1, r2 = r2, r1
    if r1 == r2:
        return r1 + r2
    return r1 + r2 + ("s" if s1 == s2 else "o")


def opportunities(uid: int, actions: list | None, board: str, won: bool, showed: bool, vpip: bool | None) -> dict:
    # 一次机会有两种结果 (0/1)，缺失或无机会记 NULL，汇总时 COUNT(column) 自动排除。
    facts = dict.fromkeys(RATIOS)
    facts.update(vpip=int(vpip) if vpip is not None else None, aggressive=0, calls=0)
    if actions is None:
        return facts  # 旧手可能只有结算时记录的 VPIP，不能假定其它动作都没做

    raises = 0
    opener = last_raiser = None
    folded_pre = False
    facts.update(vpip=0, pfr=0)
    for street, who, kind, _amount in actions:
        if street != "pre_flop":
            if who == uid:
                facts["aggressive"] += int(kind in ("bet", "raise"))
                facts["calls"] += int(kind == "call")
            continue
        if who == uid:
            if kind in ("call", "bet", "raise"):
                facts["vpip"] = 1
            if kind == "raise":
                facts["pfr"] = 1
            if kind == "fold":
                folded_pre = True
            if raises == 1 and opener != uid and facts["three_bet"] is None:
                facts["three_bet"] = int(kind == "raise")
            if raises == 2 and opener == uid and facts["fold_to_three_bet"] is None:
                facts["fold_to_three_bet"] = int(kind == "fold")
        if kind == "raise":
            if not raises:
                opener = who
            raises += 1
            last_raiser = who

    facts["saw_flop"] = int(len(board) >= 6 and not folded_pre)
    if facts["saw_flop"]:
        facts.update(wtsd=int(showed), wwsf=int(won), wsd=int(won) if showed else None)
        if last_raiser == uid:
            for street, who, kind, _amount in actions:
                if street != "flop":
                    continue
                if who == uid:
                    facts["cbet"] = int(kind == "bet")
                    break
                if kind in ("bet", "raise"):
                    break  # 翻牌圈有人抢先下注，本人没有续注机会
    return facts


def rival_shares(nets: dict):
    # 沿用排行榜的估算规则。只在整段时间的双向净额算完后取整。
    winners = {u: net for u, net in nets.items() if net > 0}
    total = sum(winners.values())
    for loser, loss in nets.items():
        if loss < 0:
            for winner, win in winners.items():
                yield winner, loser, (-loss * win) / total


def _project(hands, participants) -> tuple[list[dict], list[dict]]:
    # 只传仅本批使用的 SQL 结果到工作线程，流水每手解析一次。
    by_hand = defaultdict(list)
    for p in participants:
        by_hand[p.hand_id].append(p)
    facts, shares = [], []
    for h in hands:
        players = by_hand[h.id]
        seats = [p.seat_position for p in players if p.seat_position is not None]
        positions = position_names(seats, h.button_position) if h.button_position is not None else {}
        actions = _read_actions(h.id, h.actions)
        audit = AuditStats(h)
        nets = {p.uid: p.final_points - p.initial_points for p in players}
        for p in players:
            net = nets[p.uid]
            hole = _read_hole(h.id, p.hole_cards)
            combo = combo_of(hole) if hole else None
            facts.append(dict(
                hand_id=h.id, uid=p.uid, end_time=as_utc(h.end_time), net=net,
                net_bb=net / h.big_blind if h.big_blind else None, showed=bool(p.showed),
                position=positions.get(p.seat_position),
                combo=combo, hole_cards=hole, emotes=p.emotes,
                **audit.for_player(p.uid, combo),
                recorded_vpip=int(p.vpip) if p.vpip is not None else None,
                **opportunities(p.uid, actions, h.board or "", net > 0, bool(p.showed), p.vpip),
            ))
        for winner, loser, amount in rival_shares(nets):
            shares.append(dict(hand_id=h.id, winner=winner, loser=loser, amount=amount))
    return facts, shares


def _read_hole(hid: int, cards: str | None) -> str | None:
    if not cards:
        return None
    if re.fullmatch(_HOLE_PATTERN, cards) and cards[:2] != cards[2:]:
        return cards
    logging.getLogger(__name__).warning("skipping invalid legacy combo hand_id=%d", hid)
    return None


def valid_hole(column):
    # 旧行回填和过渡期查询共用校验。不可从 combo、亮出的单张或其他人的牌推断私牌。
    return and_(func.length(column) == 4, column.regexp_match(_HOLE_PATTERN),
                func.substr(column, 1, 2) != func.substr(column, 3, 2))


def _read_actions(hid: int, raw: str | None):
    if not raw:
        return None
    try:
        actions = json.loads(raw)
        if isinstance(actions, list) and all(
            isinstance(a, list) and len(a) == 4 and isinstance(a[0], str) and type(a[1]) is int
            and a[2] in ("fold", "check", "call", "bet", "raise") and type(a[3]) is int
            for a in actions
        ):
            return actions
    except (ValueError, RecursionError):
        pass
    # 旧记录的非关键字段无效时，只跳过对应指标，正常保留参与者和盈亏。
    logging.getLogger(__name__).warning("skipping invalid legacy actions hand_id=%d", hid)
    return None


async def _read_batch(db: AsyncSession, after: int, through: int):
    # 整手分页，动作流水只读一份。旧手即便没有明细或流水也保留盈亏。
    hands = (await db.execute(
        select(HandRecord.id, HandRecord.start_time, HandRecord.end_time, HandDetail.button_position,
               HandDetail.big_blind, HandDetail.board, HandActionLog.actions,
               HandAudit.decisions, HandAudit.rules, HandAudit.settlement)
        .outerjoin(HandDetail, HandDetail.hand_id == HandRecord.id)
        .outerjoin(HandActionLog, HandActionLog.hand_id == HandRecord.id)
        .outerjoin(HandAudit, HandAudit.hand_id == HandRecord.id)
        .where(HandRecord.id > after, HandRecord.id <= through)
        .order_by(HandRecord.id).limit(gameconfig.STATS_BATCH_HANDS)
    )).all()
    p, d = HandParticipant, HandParticipantDetail
    participants = (await db.execute(
        select(p.hand_id, p.uid, p.initial_points, p.final_points, d.seat_position, d.hole_cards, d.vpip, d.showed, d.emotes)
        .outerjoin(d, and_(d.hand_id == p.hand_id, d.uid == p.uid))
        .where(p.hand_id > after, p.hand_id <= hands[-1].id)
    )).all()
    return hands, participants


# 后台统计和本人查询共用回填锁，查统计不锁牌桌。进程内单写者保证牌谱按 id 追加并整手提交。
_locks: WeakKeyDictionary[async_sessionmaker, asyncio.Lock] = WeakKeyDictionary()
_backfill: WeakKeyDictionary[async_sessionmaker, int] = WeakKeyDictionary()


def backfill_percent(sm) -> int | None:
    return _backfill.get(sm)


@asynccontextmanager
async def _track_backfill_async(sm):
    try:
        yield
    finally:
        _backfill.pop(sm, None)


def _build_batch(hands, players, prefixes, day, contiguous):
    facts, shares = _project(hands, players)
    summary = summarize(facts, shares, prefixes, day, contiguous)
    return facts, shares, summary


@asynccontextmanager
async def stats_snapshot(sm: async_sessionmaker[AsyncSession]):
    """同一数据库的读取与增量写入共享截止手号。只锁统计，不锁牌桌和资金。"""
    async with _locks.setdefault(sm, asyncio.Lock()), _track_backfill_async(sm):
        async with sm() as db:
            through = await db.scalar(select(func.max(HandRecord.id))) or 0
            progress = await db.get(StatProgress, 1)
            after = progress.through if progress else 0
            day = progress.day_start if progress else 0
            contiguous = progress.day_contiguous if progress else True
            pending = progress.audit_pending if progress else 0
        # 旧手号不变时缓存也不变。首次提供统计快照前补齐审计指标，避免缓存部分结果。
        legacy = pending
        total = legacy + through - after
        while pending:
            _backfill[sm] = (legacy - pending) * 100 // total
            async with sm.begin() as db:
                pending = await backfill_audit(db)
            if pending or after < through:
                await asyncio.sleep(gameconfig.STATS_BATCH_YIELD_MS / 1000)
        while after < through:
            if through - after > gameconfig.STATS_BATCH_HANDS or sm in _backfill:
                _backfill[sm] = (total - through + after) * 100 // total
            async with sm() as db:
                hands, players = await _read_batch(db, after, through)
                prefixes = await read_prefixes(db, {p.uid for p in players})
            facts, shares, summary = await asyncio.to_thread(_build_batch, hands, players, prefixes, day, contiguous)
            end = hands[-1].id
            async with sm.begin() as db:
                await store_batch(db, after, end, facts, shares, summary)
            day, contiguous, _ = summary
            after = end
            if after < through:
                # 回填期间让出 CPU 和数据库写锁，兼顾共用主机的其他进程。
                await asyncio.sleep(gameconfig.STATS_BATCH_YIELD_MS / 1000)
        _backfill.pop(sm, None)
        yield through


async def project_stats(sm: async_sessionmaker[AsyncSession]) -> int:
    async with stats_snapshot(sm) as through:
        return through


async def backfill_hole_cards(sm: async_sessionmaker[AsyncSession]) -> bool:
    """仅补一批旧行的私牌，并与独立游标一起提交。返回是否还需继续。"""
    async with _locks.setdefault(sm, asyncio.Lock()), sm.begin() as db:
        progress = await db.get(StatProgress, 1, with_for_update=True)
        if not progress or not progress.hole_cards_pending:
            return False
        end = progress.hole_cards_pending
        start = max(1, end - gameconfig.STATS_BATCH_HANDS + 1)
        f, d = PlayerHandStat.__table__.c, HandParticipantDetail.__table__.c
        # 两侧都限定主键范围，避免 PostgreSQL 为每批扫描全表。明细缺失的行始终保留 NULL。
        await db.execute(
            update(PlayerHandStat.__table__).where(
                f.hand_id.between(start, end), d.hand_id.between(start, end),
                d.hand_id == f.hand_id, d.uid == f.uid, f.hole_cards.is_(None), valid_hole(d.hole_cards),
            ).values(hole_cards=d.hole_cards)
        )
        # 跳过缺号区间。拿到完整明细之后也不动 through、累计值、位置和手序。
        progress.hole_cards_pending = await db.scalar(
            select(func.max(HandRecord.id)).where(HandRecord.id < start)
        ) or 0
        return bool(progress.hole_cards_pending)


async def backfill_months(sm: async_sessionmaker[AsyncSession]) -> bool:
    """按独立游标回填旧手的自然月汇总。新手牌在正常投影中已写入，不会重复计数。"""
    async with _locks.setdefault(sm, asyncio.Lock()), sm.begin() as db:
        progress = await db.get(StatProgress, 1, with_for_update=True)
        if not progress or not progress.month_pending:
            return False
        end = progress.month_pending
        start = max(1, end - gameconfig.STATS_BATCH_HANDS + 1)
        await add_legacy_months(db, start, end)
        progress.month_pending = await db.scalar(
            select(func.max(HandRecord.id)).where(HandRecord.id < start)
        ) or 0
        return bool(progress.month_pending)


class StatWorker:
    """一个唤醒标志合并多个结算通知。任何时刻都能从最后成功的一批重放。"""

    def __init__(self, sm: async_sessionmaker[AsyncSession]):
        self.sm = sm
        self.dirty = asyncio.Event()
        self.dirty.set()
        self.failures = 0

    async def run(self):
        pending = [backfill_months, backfill_hole_cards]
        while True:
            await self.dirty.wait()
            self.dirty.clear()
            try:
                await project_stats(self.sm)
                while pending:
                    operation = pending[0]
                    if await operation(self.sm):
                        pending.append(operation)
                    pending.pop(0)
                    if not pending:
                        break
                    await asyncio.sleep(gameconfig.STATS_BATCH_YIELD_MS / 1000)
                    if self.dirty.is_set():
                        break  # 先追上刚提交的新手牌，旧牌继续从独立游标恢复。
                self.failures = 0
            except Exception as exc:
                self.failures += 1
                logging.getLogger(__name__).warning("stats refresh failed: %s", type(exc).__name__)
                self.dirty.set()
                await asyncio.sleep(min(60, 2 ** min(6, self.failures)))
