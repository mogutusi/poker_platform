"""账号停用只允许在服务器执行。保留历史和余额，在线会话按最近一次操作撤销。"""
import os
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.session import SessionStore
from app.db.models import AccountAction, User


def latest_action_id():
    return (select(AccountAction.id).where(AccountAction.uid == User.id)
            .order_by(AccountAction.id.desc()).limit(1).correlate(User).scalar_subquery())


def enabled():
    return ~select(AccountAction.id).where(
        AccountAction.id == latest_action_id(), AccountAction.disabled.is_(True)
    ).exists()


async def set_disabled(sm: async_sessionmaker[AsyncSession], name: str, disabled: bool) -> bool:
    async with sm.begin() as db:
        uid = await db.scalar(select(User.id).where(User.name == name).with_for_update())
        if uid is None:
            raise ValueError("Unknown login name")
        last = await db.scalar(select(AccountAction.disabled).where(AccountAction.uid == uid)
                               .order_by(AccountAction.id.desc()).limit(1))
        if bool(last) == disabled:
            return False
        db.add(AccountAction(uid=uid, disabled=disabled, operator=f"os_uid={os.geteuid()}",
                             changed_at=datetime.now(timezone.utc)))
        return True


async def sync_accounts(sm: async_sessionmaker[AsyncSession], store: SessionStore) -> None:
    if not len(store):
        return
    async with sm() as db:
        rows = (await db.execute(select(User.name, AccountAction.disabled, AccountAction.changed_at)
                                .select_from(User).join(AccountAction, AccountAction.id == latest_action_id()))).all()
    for name, disabled, ts in rows:
        if name:
            cutoff = ts.replace(tzinfo=timezone.utc).timestamp() if ts.tzinfo is None else ts.timestamp()
            store.revoke_all_for_name(name, issued_before=None if disabled else cutoff)
