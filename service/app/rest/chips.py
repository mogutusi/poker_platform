# 加筹码申请(0117):申请记在库里(chiprequest 表),大厅和牌桌上都能用;推送走 ws(私发给申请人和在线管理员)。
#
# 玩家:
#   POST /chips/request {amount}   开一张申请(一人同时一张,409)
#   POST /chips/cancel  {}         撤回自己待批的那张
#   POST /chips/mine    {}         我待批的那张(没有为 null)
# 管理员(ADMIN_NICKNAMES,其余 403):
#   POST /admin/requests {}                 全部待批申请(旧 → 新)
#   POST /admin/resolve  {id, approve}      批准 / 拒绝。批准 → 投 GrantChips 进 GameLoop:人在桌上按桌上规则加,
#                                           不在就直接加账户;记账幂等键 req:<id>,同一张申请绝不加两次。
#
# 状态只从 pending 走一次:UPDATE … WHERE status='pending',两个管理员同时点也只有一个生效(另一个 409)。

import logging
import time
from datetime import datetime, timezone
from typing import Callable

from fastapi import APIRouter, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.session import SessionStore
from app.core.commands import Command, GrantChips
from app.db.models import ChipRequest, User
from app.db.queries import as_utc
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_response
from app.wire.server import ChipRequestClosed, ChipRequestOpened, ServerMessage

log = logging.getLogger(__name__)

MAX_REQUEST = 1_000_000  # 单张上限:防手滑多打几个 0(与 0115 的单笔上限一致)


def make_chips_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession] | None],
    session_store: SessionStore,
    *,
    notify: Callable[[str, ServerMessage], None],
    submit: Callable[[Command], None],
    now: Callable[[], float] = time.time,
) -> APIRouter:
    router = APIRouter()

    def sm() -> async_sessionmaker[AsyncSession]:
        s = get_sessionmaker()
        assert s is not None, "chips 路由须在 DevShell.setup() 后挂载"
        return s

    def push(requester: str, msg: ServerMessage) -> None:
        # 申请人本人 + 所有管理员(在线的才收得到;不在线的下次打开时用 REST 拉)
        for nick in {requester, *gameconfig.config.admin_nicknames}:
            notify(nick, msg)

    async def uid_of(nick: str) -> int:
        async with sm()() as db:
            uid = await db.scalar(select(User.id).where(User.nickname == nick))
        if uid is None:
            raise HTTPException(status_code=500, detail="internal")
        return uid

    def require_admin(nickname: str) -> None:
        if nickname not in gameconfig.config.admin_nicknames:
            raise HTTPException(status_code=403, detail="admin only")

    @router.post("/chips/request", response_model=SecureResponse)
    async def request_chips(req: SecureRequest) -> SecureResponse:
        session, seq, params = open_request(session_store, req, now())
        amount = params.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int) or not (0 < amount <= MAX_REQUEST):
            raise HTTPException(status_code=400, detail="bad amount")
        uid = await uid_of(session.nickname)
        async with sm()() as db:
            async with db.begin():
                pending = await db.scalar(
                    select(ChipRequest.id).where(ChipRequest.uid == uid, ChipRequest.status == "pending")
                )
                if pending is not None:
                    raise HTTPException(status_code=409, detail="already pending")
                row = ChipRequest(uid=uid, amount=amount, created_at=datetime.now(timezone.utc))
                db.add(row)
                await db.flush()
                rid = row.id
        assert rid is not None
        push(session.nickname, ChipRequestOpened(id=rid, nickname=session.nickname, amount=amount))
        return seal_response(session, seq, {"id": rid, "amount": amount})

    @router.post("/chips/cancel", response_model=SecureResponse)
    async def cancel(req: SecureRequest) -> SecureResponse:
        session, seq, _ = open_request(session_store, req, now())
        uid = await uid_of(session.nickname)
        async with sm()() as db:
            async with db.begin():
                row = await db.scalar(select(ChipRequest).where(ChipRequest.uid == uid, ChipRequest.status == "pending"))
                if row is None:
                    raise HTTPException(status_code=404, detail="no pending request")
                row.status = "cancelled"
                row.resolved_at = datetime.now(timezone.utc)
                row.resolved_by = uid
                rid, amount = row.id, row.amount
        assert rid is not None
        push(
            session.nickname,
            ChipRequestClosed(id=rid, nickname=session.nickname, amount=amount, outcome="cancelled", by=session.nickname),
        )
        return seal_response(session, seq, {"status": "cancelled"})

    @router.post("/chips/mine", response_model=SecureResponse)
    async def mine(req: SecureRequest) -> SecureResponse:
        session, seq, _ = open_request(session_store, req, now())
        uid = await uid_of(session.nickname)
        async with sm()() as db:
            row = await db.scalar(select(ChipRequest).where(ChipRequest.uid == uid, ChipRequest.status == "pending"))
        pending = None if row is None else {"id": row.id, "amount": row.amount}
        return seal_response(session, seq, {"pending": pending})

    @router.post("/admin/requests", response_model=SecureResponse)
    async def pending_list(req: SecureRequest) -> SecureResponse:
        session, seq, _ = open_request(session_store, req, now())
        require_admin(session.nickname)
        async with sm()() as db:
            rows = (
                await db.execute(
                    select(ChipRequest.id, User.nickname, ChipRequest.amount, ChipRequest.created_at)
                    .join(User, User.id == ChipRequest.uid)
                    .where(ChipRequest.status == "pending")
                    .order_by(ChipRequest.id)
                )
            ).all()
        body = {
            "requests": [
                {"id": i, "nickname": n, "amount": a, "created_at": as_utc(t).isoformat()} for i, n, a, t in rows
            ]
        }
        return seal_response(session, seq, body)

    @router.post("/admin/resolve", response_model=SecureResponse)
    async def resolve(req: SecureRequest) -> SecureResponse:
        session, seq, params = open_request(session_store, req, now())
        require_admin(session.nickname)
        rid = params.get("id")
        approve = params.get("approve")
        if isinstance(rid, bool) or not isinstance(rid, int) or not isinstance(approve, bool):
            raise HTTPException(status_code=400, detail="bad request")
        admin_uid = await uid_of(session.nickname)
        async with sm()() as db:
            async with db.begin():
                found = (
                    await db.execute(
                        select(ChipRequest.uid, ChipRequest.amount, User.nickname)
                        .join(User, User.id == ChipRequest.uid)
                        .where(ChipRequest.id == rid)
                    )
                ).first()
                if found is None:
                    raise HTTPException(status_code=404, detail="no such request")
                target_uid, amount, target = found
                done = await db.execute(
                    update(ChipRequest)
                    .where(ChipRequest.id == rid, ChipRequest.status == "pending")
                    .values(
                        status="approved" if approve else "rejected",
                        resolved_at=datetime.now(timezone.utc),
                        resolved_by=admin_uid,
                    )
                )
                if done.rowcount != 1:
                    raise HTTPException(status_code=409, detail="already resolved")
                if approve:
                    # 进 GameLoop 加筹码。投不进去(队列满)就整笔回滚,申请保持 pending,管理员再点一次即可。
                    try:
                        submit(
                            GrantChips(
                                origin=None,
                                target=target,
                                target_uid=target_uid,
                                amount=amount,
                                admin=session.nickname,
                                admin_uid=admin_uid,
                                request_id=rid,
                            )
                        )
                    except Exception:
                        log.exception("resolve: could not submit GrantChips id=%s", rid)
                        raise HTTPException(status_code=503, detail="busy, try again")
        push(
            target,
            ChipRequestClosed(
                id=rid, nickname=target, amount=amount, outcome="approved" if approve else "rejected", by=session.nickname
            ),
        )
        return seal_response(session, seq, {"status": "approved" if approve else "rejected"})

    return router
