"""从手尾审计提取行动用时和 27 胜局。排行榜只读汇总值。"""

import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json

from sqlalchemy import bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import gameconfig
from app.db.models import HandAudit, HandRecord, MonthlyTotal, PlayerHandStat, PositionTotal, StatProgress
from app.db.queries import as_utc
from app.db.stat_totals import audit_counts, day_start, month_key


def _read_json(raw: str | None):
    if raw:
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            pass
    return None


def thinking_times(start: datetime, end: datetime, raw: str | None) -> dict[int, tuple[int, int]]:
    """每个 UID 的主动行动总微秒数与样本数。保留即时操作的 0，跳过无法确定的区间。"""
    decisions = _read_json(raw)
    if not isinstance(decisions, list):
        return {}
    start, end = as_utc(start), as_utc(end)
    since = start
    totals = {}
    for item in decisions:
        if not isinstance(item, dict):
            since = None
            continue
        action, reason = item.get("action"), item.get("reason")
        if action in ("rit_yes", "rit_no", "run_once"):
            continue
        if reason in ("leave_room", "offline_cleanup"):
            # 非行动人退桌不会切换回合。旧审计缺少此标记，下一次行动的起点无法确定。
            if item.get("in_turn") is False:
                continue
            if item.get("in_turn") is not True:
                since = None
                continue
        elif reason not in ("player", "action_timeout", "offline_timeout"):
            since = None
            continue
        if action not in ("fold", "check", "call", "bet", "raise"):
            since = None
            continue
        try:
            at = datetime.fromisoformat(item.get("at"))
        except (TypeError, ValueError):
            since = None
            continue
        if at.tzinfo is None or not start <= at <= end:
            since = None
            continue
        uid = item.get("uid")
        if reason == "player" and type(uid) is int and since is not None and at >= since:
            elapsed = (at - since) // timedelta(microseconds=1)
            total, count = totals.get(uid, (0, 0))
            totals[uid] = total + elapsed, count + 1
        # 超时或当前行动人离桌结束了其回合，只为下一人定起点。
        since = at
    return totals


class AuditStats:
    """每手解析一次。胜局与结算时触发 7-2 奖励的条件一致，奖励金额可能为零。"""

    def __init__(self, hand):
        self.times = thinking_times(hand.start_time, hand.end_time, hand.decisions)
        rules = _read_json(hand.rules)
        self.enabled = rules.get("seven_deuce") if isinstance(rules, dict) else None
        self.won_pot = {}
        if self.enabled is True:
            settlement = _read_json(hand.settlement)
            if isinstance(settlement, dict) and isinstance(settlement.get("players"), list):
                # winnings 汇总了各底池和两次发牌的派彩，不包含退注和奖励。
                self.won_pot = {
                    p["uid"]: p["winnings"] > 0 for p in settlement["players"]
                    if isinstance(p, dict) and type(p.get("uid")) is int and type(p.get("winnings")) is int
                }

    def for_player(self, uid: int, combo: str | None) -> dict:
        elapsed, count = self.times.get(uid, (0, 0))
        win = None
        if self.enabled is False or self.won_pot.get(uid) is False:
            win = 0
        elif self.won_pot.get(uid) and combo:
            win = int(combo in ("72o", "72s"))
        return dict(think_us=elapsed, think_samples=count, seven_deuce_win=win)


def _legacy_deltas(hands, players, day: int, month_pending: int):
    audits = {h.id: AuditStats(h) for h in hands}
    facts = []
    positions, months = defaultdict(Counter), defaultdict(Counter)
    for p in players:
        stats = audits[p.hand_id].for_player(p.uid, p.combo)
        if not stats["think_samples"] and stats["seven_deuce_win"] is None:
            continue
        facts.append(dict(hand_id=p.hand_id, uid=p.uid, **stats))
        delta = {"extra_" + key: value for key, value in audit_counts(stats).items()}
        end = as_utc(p.end_time)
        for daily in ((False, True) if day_start(end) == day else (False,)):
            positions[daily, p.uid, p.position or ""].update(delta)
        # 月汇总游标尚未处理的部分，稍后会从逐手数据直接计入。
        if p.hand_id > month_pending:
            months[month_key(end), p.uid].update(delta)
    return facts, (
        (PositionTotal, [dict(daily=d, uid=u, position=p, **v) for (d, u, p), v in positions.items()]),
        (MonthlyTotal, [dict(month=m, uid=u, **v) for (m, u), v in months.items()]),
    )


async def backfill_audit(db: AsyncSession) -> int:
    """只读旧审计和已投影的位置。逐手数据、累计增量和游标在同一事务中提交。"""
    progress = await db.get(StatProgress, 1, with_for_update=True)
    size = gameconfig.STATS_BATCH_HANDS
    hands = (await db.execute(
        select(HandRecord.id, HandRecord.start_time, HandRecord.end_time,
               HandAudit.decisions, HandAudit.rules, HandAudit.settlement)
        .join(HandAudit, HandAudit.hand_id == HandRecord.id)
        .where(HandAudit.hand_id <= progress.audit_pending)
        .order_by(HandAudit.hand_id.desc()).limit(size + 1)
    )).all()
    progress.audit_pending = hands.pop().id if len(hands) > size else 0
    f = PlayerHandStat
    # 起手组合早于原牌列，升级时无需等待底牌回填。
    players = (await db.execute(
        select(f.hand_id, f.uid, f.end_time, f.position, f.combo)
        .where(f.hand_id.in_([h.id for h in hands]))
    )).all()
    facts, deltas = await asyncio.to_thread(_legacy_deltas, hands, players, progress.day_start, progress.month_pending)
    if facts:
        await db.execute(update(f), facts)
    for model, changes in deltas:
        if changes:
            await db.execute(update(model).values(
                think_us=model.think_us + bindparam("extra_think_us"),
                think_samples=model.think_samples + bindparam("extra_think_samples"),
                seven_deuce_wins=model.seven_deuce_wins + bindparam("extra_seven_deuce_wins"),
                seven_deuce_hands=model.seven_deuce_hands + bindparam("extra_seven_deuce_hands"),
            ), changes)
    return progress.audit_pending
