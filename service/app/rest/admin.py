# 管理员 REST(0115):加筹码账本。只有 ADMIN_NICKNAMES 里的账号能读。
#
# POST /admin/grants(加密信封,内层参数 {limit?}):最近的加码记录(新→旧)+ 每个人累计被加了多少。
# 线下收钱、线上手动加码,靠它对账:谁、什么时候、加给谁、多少、加到了哪(桌上 / 手尾 / 账户)。

import time
from datetime import datetime
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app import gameconfig
from app.auth.session import SessionStore
from app.db.models import ChipGrant, User
from app.db.queries import as_utc
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_response

GRANTS_DEFAULT_LIMIT = 200
GRANTS_MAX_LIMIT = 1000


class GrantRow(BaseModel):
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
        session, seq, params = open_request(session_store, req, now())
        if session.nickname not in gameconfig.config.admin_nicknames:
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
                        ChipGrant.amount, ChipGrant.room, ChipGrant.applied,
                    )
                    .join(admin_user, admin_user.id == ChipGrant.admin_uid)
                    .join(target_user, target_user.id == ChipGrant.target_uid)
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
                GrantRow(created_at=as_utc(t), admin=a, nickname=n, amount=amt, room=r, applied=ap).model_dump(mode="json")
                for t, a, n, amt, r, ap in rows
            ],
            "totals": [GrantTotal(nickname=n, total=int(tot), count=int(c)).model_dump() for n, tot, c in totals],
        }
        return seal_response(session, seq, body)

    return router
