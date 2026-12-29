"""公开资金读模型。充值只认已经入账的 ChipGrant，禁止返回私人流水和对账字段。"""

from datetime import datetime

from sqlalchemy import func, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChipGrant, DirectGrant, TableBalance, User, WalletEntry


def _during(column, start: datetime | None, end: datetime | None):
    return (column >= start, column < end) if start is not None else ()


async def public_balances(db: AsyncSession, start: datetime | None, end: datetime | None):
    """从同一 SQL 快照取余额与所选期间的充值合计。按 UID 合并，保留无充值记录的账号。"""
    credits = (
        select(ChipGrant.target_uid.label("uid"), func.sum(ChipGrant.amount).label("amount"),
               func.count().label("count"))
        .where(*_during(ChipGrant.created_at, start, end))
        .group_by(ChipGrant.target_uid)
    ).subquery()
    return (await db.execute(
        select(User.id, User.nickname, User.points, func.coalesce(TableBalance.points, 0),
               func.coalesce(credits.c.amount, 0), func.coalesce(credits.c.count, 0))
        .outerjoin(TableBalance, TableBalance.uid == User.id)
        .outerjoin(credits, credits.c.uid == User.id)
    )).all()


async def public_credits(
    db: AsyncSession, *, trial: bool, before: int | None, limit: int,
    start: datetime | None, end: datetime | None,
):
    # 开服积分不是充值。试运营与正式运营使用独立且不可切换模式的库，各读一份权威记录。
    # 不从现有账户余额重建开服记录；不返回私有流水的 reference、付款信息或直发备注。
    if trial:
        w = WalletEntry
        statement = (
            select(w.id, User.nickname, w.points - w.points_before, literal("initial_credit"), w.created_at)
            .join(User, User.id == w.uid)
            .where(text("kind = 'initial_credit'"), *_during(w.created_at, start, end))
        )
        if before is not None:
            statement = statement.where(w.id < before)
        return (await db.execute(statement.order_by(w.id.desc()).limit(limit + 1))).all()

    g = ChipGrant
    statement = (
        select(g.id, User.nickname, g.amount, g.grant_key, g.created_at)
        .join(User, User.id == g.target_uid)
        .where(*_during(g.created_at, start, end))
    )
    if before is not None:
        statement = statement.where(g.id < before)
    page = (await db.execute(statement.order_by(g.id.desc()).limit(limit + 1))).all()
    # 只按本页对应的申请主键查直发。避免把整张直发表的主键转字符串后逐行比较。
    request_ids = set()
    for row in page:
        prefix, _, value = row.grant_key.partition(":")
        if prefix == "req" and value.isascii() and value.isdecimal() and 0 < int(value) <= 2_147_483_647:
            request_ids.add(int(value))
    direct = set()
    if request_ids:
        ids = await db.scalars(select(DirectGrant.request_id).where(DirectGrant.request_id.in_(request_ids)))
        direct = {f"req:{i}" for i in ids}
    return [(i, nickname, amount, "direct_grant" if key in direct else "grant", created)
            for i, nickname, amount, key, created in page]
