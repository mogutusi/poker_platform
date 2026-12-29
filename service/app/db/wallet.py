"""账户资金互斥和持有上限。所有判断使用登录时确认的 UID，昵称仅展示。"""
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import gameconfig
from app.db.accounts import enabled
from app.db.models import ChipRequest, User, Withdrawal


def active_withdrawal(uid: int):
    return select(Withdrawal).where(Withdrawal.uid == uid, Withdrawal.status.in_(("pending", "paid")))


def active_grant(uid: int):
    return select(ChipRequest).where(ChipRequest.uid == uid, ChipRequest.status.in_(("pending", "issuing")))


async def room_account(db: AsyncSession, uid: int, nickname: str | None, name: str | None):
    # 身份、余额和两种互斥条件来自同一个 SQL 快照。只返回标量，不装载整份申请。
    stmt = select(User.points, active_withdrawal(uid).exists(), active_grant(uid).exists()).where(
        User.id == uid, User.nickname == nickname, enabled()
    )
    if name is not None:
        stmt = stmt.where(User.name == name)
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise ValueError("join account unavailable")
    return row


async def lock_account(db: AsyncSession, uid: int):
    # 同 UID 的申请、批准、直发、提现先取相同账户的写锁。SQLite 没有 FOR UPDATE，
    # 用无值变更的写语句开启写事务，避免多个读事务先后在过时快照上决策。
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(User).where(User.id == uid).values(points=User.points))
    return (await db.execute(
        select(User.id, User.name, User.nickname, User.points).where(User.id == uid).with_for_update()
    )).one_or_none()


async def within_limit(db: AsyncSession, uid: int, amount: int) -> bool:
    # 收款人必须已离房且没有桌额。发放上限只检查账户，不限制赢牌和退桌。
    account = await db.scalar(select(User.points).where(User.id == uid))
    return account is not None and 0 < amount and account + amount <= gameconfig.config.CHIP_HOLDING_LIMIT
