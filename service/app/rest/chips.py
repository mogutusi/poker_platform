"""筹码申请和直发。只有登录名决定审批权限，记账按 UID，审批提交后可靠投递。"""
import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.shell.journal import BalanceView
from app.shell.account_locks import AccountLocks
from app.auth.session import Session, SessionStore
from app.core.commands import Command, GrantChips
from app.db.accounts import enabled
from app.db.models import ChipRequest, DirectGrant, TableBalance, User
from app.db.queries import as_utc
from app.db.wallet import active_grant, active_withdrawal, grant_capacity, lock_account
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_response
from app.rest.wallet import client_id, make_wallet_router, note, positive, require_admin, require_supply, view
from app.wire.server import ChipRequestClosed, ChipRequestOpened, ServerMessage

log = logging.getLogger(__name__)
MAX_REQUEST = 1_000_000


def _balances(uid: int, points: int, table: int | None, views: dict[int, BalanceView] | None) -> tuple[int, int]:
    # 日志已落盘但还未写回数据库时，以同一份最新快照的账户和桌额为准。
    projected = views.get(uid) if views else None
    return (projected.points, projected.table) if projected else (points, table or 0)


async def _check_grant(
    db: AsyncSession, uid: int, amount: int, views: dict[int, BalanceView] | None, *, opening: bool
) -> None:
    if await db.scalar(active_withdrawal(uid)):
        raise HTTPException(409, "withdrawal active")
    statuses = ("pending", "issuing") if opening else ("issuing",)
    if await db.scalar(select(ChipRequest.id).where(ChipRequest.uid == uid, ChipRequest.status.in_(statuses))):
        raise HTTPException(409, "already pending")
    balances = (await db.execute(
        select(User.points, TableBalance.points).outerjoin(TableBalance, TableBalance.uid == User.id)
        .where(User.id == uid, User.name.is_not(None), enabled())
    )).one_or_none()
    if balances is None:
        raise HTTPException(404, "no such player")
    if amount > grant_capacity(*_balances(uid, *balances, views)):
        raise HTTPException(409, "holding limit")


def make_chips_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession] | None],
    session_store: SessionStore,
    *,
    notify: Callable[[str, ServerMessage], None],
    submit: Callable[[Command], None],
    join_gate: AccountLocks,
    views: dict[int, BalanceView] | None = None,
    in_room: Callable[[int], bool],
    now: Callable[[], float] = time.time,
) -> APIRouter:
    router = APIRouter()

    def sm() -> async_sessionmaker[AsyncSession]:
        maker = get_sessionmaker()
        assert maker is not None
        return maker

    def push(account: str, msg: ServerMessage) -> None:
        for name in {account, gameconfig.config.CHIP_ADMIN_NAME}:
            notify(name, msg)

    def deliver(session: Session, target, amount: int, rid: int) -> None:
        # 即使队列满或进程退出，issuing 也会由补偿协程重投。
        try:
            submit(GrantChips(
                origin=None, target=target.nickname, target_uid=target.id, amount=amount,
                admin=session.nickname, admin_uid=session.uid, request_id=rid, target_account=target.name,
            ))
        except asyncio.QueueFull:
            log.warning("grant queued in database request_id=%s", rid)

    router.include_router(make_wallet_router(sm, session_store, now, join_gate, in_room, views=views))

    @router.post("/chips/request")
    async def request_chips(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(session_store, req, now(), "/chips/request")
        amount = positive(params.get("amount"), MAX_REQUEST)
        uid = session.uid
        async with join_gate.for_uid(uid), sm().begin() as db:
            await require_supply(db)
            target = await lock_account(db, uid)
            if not target or target.name != session.name:
                raise HTTPException(401, "unauthorized")
            await _check_grant(db, uid, amount, views, opening=True)
            row = ChipRequest(uid=uid, amount=amount, created_at=datetime.fromtimestamp(now(), timezone.utc))
            db.add(row)
            await db.flush()
            rid = row.id
        push(session.name, ChipRequestOpened(id=rid, nickname=target.nickname, amount=amount))
        return seal_response(session, context, {"id": rid, "amount": amount})

    @router.post("/chips/cancel")
    async def cancel(req: SecureRequest) -> SecureResponse:
        session, context, _ = open_request(session_store, req, now(), "/chips/cancel")
        async with join_gate.for_uid(session.uid), sm().begin() as db:
            row = (await db.execute(
                update(ChipRequest)
                .where(ChipRequest.uid == session.uid, ChipRequest.status == "pending")
                .values(status="cancelled", resolved_at=datetime.fromtimestamp(now(), timezone.utc), resolved_by=session.uid)
                .returning(ChipRequest.id, ChipRequest.amount)
            )).first()
            if row is None:
                raise HTTPException(404, "no pending request")
            rid, amount = row
        push(session.name, ChipRequestClosed(id=rid, nickname=session.nickname, amount=amount,
                                             outcome="cancelled", by=session.nickname))
        return seal_response(session, context, {"status": "cancelled"})

    @router.post("/chips/mine")
    async def mine(req: SecureRequest) -> SecureResponse:
        session, context, _ = open_request(session_store, req, now(), "/chips/mine")
        uid = session.uid
        async with sm()() as db:
            row = await db.scalar(active_grant(uid))
            withdrawal = await db.scalar(active_withdrawal(uid))
            account, held = (await db.execute(
                select(User.points, TableBalance.points).outerjoin(TableBalance, TableBalance.uid == User.id)
                .where(User.id == uid)
            )).one()
        pending = {"id": row.id, "amount": row.amount} if row and row.status == "pending" else None
        account, table = _balances(uid, account, held, views)
        seated = in_room(uid) or table > 0
        return seal_response(session, context, {
            "pending": pending, "issuing": row is not None and row.status == "issuing", "in_room": seated,
            "withdrawal": view(withdrawal, session.nickname),
            "operation_mode": gameconfig.OPERATION_MODE,
            "points": account, "holding_limit": gameconfig.config.CHIP_HOLDING_LIMIT,
            "grant_capacity": 0 if withdrawal else grant_capacity(account, table),
        })

    @router.post("/admin/requests")
    async def pending_list(req: SecureRequest) -> SecureResponse:
        session, context, _ = open_request(session_store, req, now(), "/admin/requests")
        require_admin(session.name)
        async with sm()() as db:
            rows = (await db.execute(
                select(ChipRequest.id, User.id, User.nickname, ChipRequest.amount, ChipRequest.created_at)
                .join(User, User.id == ChipRequest.uid).where(ChipRequest.status == "pending").order_by(ChipRequest.id)
            )).all()
        return seal_response(session, context, {"requests": [
            dict(id=i, uid=uid, nickname=n, amount=a, created_at=as_utc(t).isoformat()) for i, uid, n, a, t in rows
        ]})

    @router.post("/admin/resolve")
    async def resolve(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(session_store, req, now(), "/admin/resolve")
        require_admin(session.name)
        rid, approve = positive(params.get("id")), params.get("approve")
        if not isinstance(approve, bool):
            raise HTTPException(400, "bad request")
        # 等待期间不占用数据库连接，持锁后重新确认申请的归属和状态。
        async with sm()() as lookup:
            uid = await lookup.scalar(select(ChipRequest.uid).where(ChipRequest.id == rid))
        if uid is None:
            raise HTTPException(404, "no such request")
        async with join_gate.for_uid(uid), sm().begin() as db:
            if approve:
                await require_supply(db)
            row = await db.get(ChipRequest, rid)
            if row is None or row.uid != uid:
                raise HTTPException(404, "no such request")
            if row.status != "pending":
                raise HTTPException(409, "already resolved")
            target = await lock_account(db, row.uid)
            if approve:
                await _check_grant(db, row.uid, row.amount, views, opening=False)
            done = await db.execute(
                update(ChipRequest)
                .where(ChipRequest.id == rid, ChipRequest.status == "pending")
                .values(status="issuing" if approve else "rejected",
                        resolved_at=datetime.fromtimestamp(now(), timezone.utc), resolved_by=session.uid)
            )
            if done.rowcount != 1:
                raise HTTPException(409, "already resolved")
        if approve:
            deliver(session, target, row.amount, rid)
        else:
            push(target.name, ChipRequestClosed(id=rid, nickname=target.nickname, amount=row.amount,
                                                 outcome="rejected", by=session.nickname))
        # HTTP 确认审批决定，到账通知须等 GameLoop 提交。
        return seal_response(session, context, {"status": "approved" if approve else "rejected"})

    @router.post("/admin/players")
    async def players(req: SecureRequest) -> SecureResponse:
        session, context, _ = open_request(session_store, req, now(), "/admin/players")
        require_admin(session.name)
        async with sm()() as db:
            rows = (await db.execute(
                select(User.id, User.nickname, User.points, TableBalance.points)
                .outerjoin(TableBalance, TableBalance.uid == User.id)
                .where(User.id != session.uid, User.name.is_not(None), enabled(),
                       ~active_grant(User.id).exists(), ~active_withdrawal(User.id).exists())
                .order_by(User.id)
            )).all()
        recipients = []
        for uid, nick, points, held in rows:
            account, table = _balances(uid, points, held, views)
            recipients.append(dict(uid=uid, nickname=nick, points=account, in_room=in_room(uid) or table > 0,
                                   grant_capacity=grant_capacity(account, table)))
        return seal_response(session, context, {"players": recipients})

    @router.post("/admin/grant")
    async def grant(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(session_store, req, now(), "/admin/grant")
        require_admin(session.name)
        uid = positive(params.get("uid"))
        if uid == session.uid:
            raise HTTPException(403, "use request for own account")
        amount, key, reason = positive(params.get("amount"), MAX_REQUEST), client_id(params), note(params.get("reason"))
        try:
            async with join_gate.for_uid(uid), sm().begin() as db:
                await require_supply(db)
                target = await lock_account(db, uid)
                if not target or not target.name:
                    raise HTTPException(404, "no such player")
                old = (await db.execute(
                    select(ChipRequest, DirectGrant.reason).join(DirectGrant, DirectGrant.request_id == ChipRequest.id)
                    .where(DirectGrant.client_id == key)
                )).first()
                if old:
                    row, old_reason = old
                    if (row.uid, row.amount, row.resolved_by, old_reason) != (uid, amount, session.uid, reason):
                        raise HTTPException(409, "client id reused")
                    if row.status not in ("approved", "issuing"):
                        raise HTTPException(409, "grant declined")
                    return seal_response(session, context, dict(id=row.id, status=row.status))
                await _check_grant(db, uid, amount, views, opening=True)
                at = datetime.fromtimestamp(now(), timezone.utc)
                row = ChipRequest(uid=uid, amount=amount, created_at=at, status="issuing",
                                  resolved_at=at, resolved_by=session.uid)
                db.add(row)
                await db.flush()
                db.add(DirectGrant(request_id=row.id, client_id=key, reason=reason))
        except IntegrityError as exc:
            if "directgrant_client_id" in str(exc.orig) or "directgrant.client_id" in str(exc.orig):
                raise HTTPException(409, "client id reused") from exc
            raise
        deliver(session, target, amount, row.id)
        return seal_response(session, context, dict(id=row.id, status="issuing"))

    return router
