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
    # 申请积分不冻结入房。发放和入房都由同一个 GameLoop 顺序处理。
    stmt = select(User.points, active_withdrawal(uid).exists()).where(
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


def grant_capacity(points: int, table_points: int) -> int:
    # 桌额包含本手锁筹，不因下注、买入或退桌改变可领额度。
    return max(0, gameconfig.config.CHIP_HOLDING_LIMIT - points - table_points)
