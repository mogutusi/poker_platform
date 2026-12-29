"""同一数据库中每次发行和提现均与对应余额变更一起提交。"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlalchemy import inspect, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.db.models import ChipSupply
from app.db.supply_v1 import HISTORY, INITIALIZE

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Reconciliation:
    opening: int
    issued: int
    withdrawn: int
    expected: int
    accounts: int
    tables: int
    actual: int
    difference: int
    legacy: bool
    issue: str | None
    frozen: bool
    frozen_reason: str | None

    @property
    def ok(self) -> bool:
        return not self.frozen and self.issue is None


async def initialize_supply(sm: Sessions) -> None:
    """仅供未版本化的开发库首次建表、导入种子后使用。生产依赖迁移，丢失汇总禁止重建。"""
    if gameconfig.APP_ENV != "development":
        return
    async with sm.begin() as db:
        if await db.get(ChipSupply, 1) is None and not await db.run_sync(
            lambda session: inspect(session.connection()).has_table("alembic_version")
        ):
            await db.execute(text(INITIALIZE))


async def _lock(db: AsyncSession, *, shared: bool = False) -> ChipSupply | None:
    # 与资金变更共用锁，防止对账后、写入暂停标记前另一笔发行提交。
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(ChipSupply).where(ChipSupply.id == 1).values(id=1))
    # PostgreSQL 的申请、审批只读标记，可以并发。实际发行和扣款独占同一行。
    return await db.scalar(select(ChipSupply).where(ChipSupply.id == 1).with_for_update(read=shared))


async def lock_supply(db: AsyncSession, *, shared: bool = False) -> ChipSupply | None:
    """在资金事务内调用，汇总缺失或已暂停时拒绝新操作。"""
    row = await _lock(db, shared=shared)
    if row is None or row.frozen_at is not None or row.frozen_reason is not None:
        return None
    # 资金入口低频，生产再查一次当前余额，覆盖两次周期检查之间的时间。
    # 此处拒绝会随外层事务回滚，持久暂停由独立的 verify_and_guard 事务负责。
    if gameconfig.APP_ENV == "production" and not (await _snapshot(db, deep=False)).ok:
        return None
    return row


# 周期核对只扫账户与桌额，并按 (uid, id) 索引取每人最后一笔。读同一个语句快照，
# 防止买入、退桌时分开读到两次已提交的余额。未结算下注保持开局锁定额。
_SNAPSHOT = """
SELECT s.opening, s.issued, s.withdrawn, s.legacy, s.frozen_at, s.frozen_reason,
       COALESCE((SELECT SUM(points) FROM "user"), 0) AS accounts,
       COALESCE((SELECT SUM(points) FROM tablebalance), 0) AS tables,
       EXISTS (SELECT 1 FROM "user" WHERE points < 0) OR
       EXISTS (SELECT 1 FROM tablebalance WHERE points < 0) AS negative,
       EXISTS (
           SELECT 1 FROM "user" u LEFT JOIN tablebalance t ON t.uid = u.id
           JOIN walletentry w ON w.id = (
               SELECT id FROM walletentry WHERE uid = u.id ORDER BY id DESC LIMIT 1
           )
           WHERE w.points <> u.points OR w.table_points <> COALESCE(t.points, 0)
       ) AS mismatch
FROM (SELECT 1 AS id) one_row LEFT JOIN chipsupply s ON s.id = one_row.id
"""
_DEEP = HISTORY + """
SELECT snapshot.*, audit.issue, audit.opening AS historical_opening,
       audit.issued AS historical_issued, audit.withdrawn AS historical_withdrawn
FROM (""" + _SNAPSHOT + """) snapshot CROSS JOIN audit
"""


async def _snapshot(db: AsyncSession, *, deep: bool) -> Reconciliation:
    row = (await db.execute(text(_DEEP if deep else _SNAPSHOT))).one()
    opening, issued, withdrawn = (int(value or 0) for value in (row.opening, row.issued, row.withdrawn))
    accounts, tables = int(row.accounts), int(row.tables)
    expected, actual = opening + issued - withdrawn, accounts + tables
    issue = None
    if row.opening is None:
        issue = "supply_missing"
    elif row.negative or min(opening, issued, withdrawn) < 0:
        issue = "negative_balance"
    elif actual != expected:
        issue = "supply_mismatch"
    elif row.mismatch:
        issue = "wallet_balance_mismatch"
    elif deep:
        issue = row.issue
        if (opening, issued, withdrawn) != (row.historical_opening, row.historical_issued, row.historical_withdrawn):
            issue = "wallet_totals_mismatch"
    frozen = row.frozen_at is not None or row.frozen_reason is not None or row.opening is None
    return Reconciliation(opening, issued, withdrawn, expected, accounts, tables, actual, actual - expected,
                          bool(row.legacy), issue, frozen, row.frozen_reason)


async def reconcile(sm: Sessions) -> Reconciliation:
    """只读复核，包括旧库流水连续性和累计数。"""
    async with sm() as db:
        return await _snapshot(db, deep=True)


async def verify_and_guard(sm: Sessions, *, deep: bool = False, release: bool = False) -> Reconciliation:
    """检测到差异则持久暂停。仅明确要求解除且重查全量流水正常时解除。"""
    async with sm.begin() as db:
        row = await _lock(db)
        report = await _snapshot(db, deep=deep or release)
        if row is None:
            return report
        if report.issue:
            if row.frozen_at is None:
                row.frozen_at = datetime.now(timezone.utc)
                row.frozen_reason = report.issue
            return replace(report, frozen=True, frozen_reason=row.frozen_reason)
        if release and report.frozen:
            row.frozen_at = row.frozen_reason = None
            row.reviewed_at = datetime.now(timezone.utc)
            return replace(report, frozen=False, frozen_reason=None)
        return report
