# 管理员 REST(0115):加筹码账本。仅限筹码管理员按登录名读取。
#
# POST /admin/grants(加密信封,内层参数 {limit?}):最近的加码记录(新→旧)+ 每个人累计被加了多少。
# 线下收钱、线上手动加码,靠它对账:谁、什么时候、加给谁、多少、加到了哪(桌上 / 手尾 / 账户)。

import time
from datetime import datetime
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import String, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app import gameconfig
from app.auth.session import SessionStore
from app.db.models import ChipGrant, DirectGrant, User
from app.db.queries import as_utc
from app.rest.cpu import run_cpu
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_for_token

GRANTS_DEFAULT_LIMIT = 200
GRANTS_MAX_LIMIT = 1000


class GrantRow(BaseModel):
    admin_uid: int
    target_uid: int
    grant_key: str
    reason: str | None
    created_at: datetime
    admin: str
    nickname: str
    amount: int
    room: str
    applied: str  # seat / after_hand / account


class GrantTotal(BaseModel):
    nickname: str
    total: int
    count: int


def make_admin_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession] | None],
    session_store: SessionStore,
    now: Callable[[], float] = time.time,
) -> APIRouter:
    router = APIRouter()

    @router.post("/admin/grants", response_model=SecureResponse)
    async def grants(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(session_store, req, now(), "/admin/grants")
        if not gameconfig.is_chip_admin(session.name):
            raise HTTPException(status_code=403, detail="admin only")
        limit = params.get("limit", GRANTS_DEFAULT_LIMIT)
        if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= GRANTS_MAX_LIMIT):
            raise HTTPException(status_code=400, detail="bad request")
        sm = get_sessionmaker()
        assert sm is not None, "admin 路由须在 DevShell.setup() 后挂载"
        admin_user = aliased(User)
        target_user = aliased(User)
        async with sm() as db:
            rows = (
                await db.execute(
                    select(
                        ChipGrant.created_at, admin_user.nickname, target_user.nickname,
                        ChipGrant.amount, ChipGrant.room, ChipGrant.applied, ChipGrant.admin_uid,
                        ChipGrant.target_uid, ChipGrant.grant_key, DirectGrant.reason,
                    )
                    .join(admin_user, admin_user.id == ChipGrant.admin_uid)
                    .join(target_user, target_user.id == ChipGrant.target_uid)
                    .outerjoin(DirectGrant, ChipGrant.grant_key == 'req:' + DirectGrant.request_id.cast(String))
                    .order_by(ChipGrant.id.desc())
                    .limit(limit)
                )
            ).all()
            totals = (
                await db.execute(
                    select(target_user.nickname, func.sum(ChipGrant.amount), func.count(ChipGrant.id))
                    .join(target_user, target_user.id == ChipGrant.target_uid)
                    .group_by(target_user.nickname)
                    .order_by(func.sum(ChipGrant.amount).desc())
                )
            ).all()
        body = {
            "grants": [
                GrantRow(created_at=as_utc(t), admin=a, nickname=n, amount=amt, room=r, applied=ap,
                         admin_uid=by, target_uid=uid, grant_key=key, reason=reason).model_dump(mode="json")
                for t, a, n, amt, r, ap, by, uid, key, reason in rows
            ],
            "totals": [GrantTotal(nickname=n, total=int(tot), count=int(c)).model_dump() for n, tot, c in totals],
        }
        return await run_cpu(seal_for_token, session.token, context, body)

    return router
