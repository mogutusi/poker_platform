"""提现只在大厅发起。入桌和冻结共享门锁，余额变化与流水同事务提交。"""
import re
from collections.abc import Callable
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.shell.journal import BalanceView
from app.shell.account_locks import AccountLocks
from app.auth.session import SessionStore
from app.db.models import ChipSupply, TableBalance, User, WalletEntry, Withdrawal
from app.db.queries import as_utc
from app.db.reconciliation import lock_supply
from app.db.wallet import active_grant, active_withdrawal, lock_account
from app.rest.cpu import run_cpu
from app.rest.secure import SecureRequest, SecureResponse, open_request, seal_for_token, seal_response


def require_admin(name: str) -> None:
    if not gameconfig.is_chip_admin(name):
        raise HTTPException(403, "admin only")


async def require_supply(db: AsyncSession, *, debit: bool = False) -> ChipSupply:
    supply = await lock_supply(db, shared=not debit)
    if supply is None:
        raise HTTPException(503, "funds paused")
    return supply


def positive(value: object, maximum: int = 2_147_483_647) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= maximum:
        raise HTTPException(400, "bad amount or id")
    return value


def note(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 or not value.strip().isprintable():
        raise HTTPException(400, "bad reference")
    return value.strip()


def client_id(params: dict) -> str:
    value = params.get("client_id")
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,64}", value):
        raise HTTPException(400, "bad client id")
    return value


def view(row: Withdrawal | None, nickname: str) -> dict | None:
    if row is None:
        return None
    return dict(id=row.id, uid=row.uid, nickname=nickname, amount=row.amount, status=row.status,
                created_at=as_utc(row.created_at).isoformat(),
                paid_at=as_utc(row.resolved_at).isoformat() if row.status == "paid" else None)


def make_wallet_router(
    sm: Callable[[], async_sessionmaker[AsyncSession]],
    sessions: SessionStore,
    now: Callable[[], float],
    join_gate: AccountLocks,
    in_room: Callable[[int], bool],
    views: dict[int, BalanceView] | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.post("/chips/wallet")
    async def wallet(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(sessions, req, now(), "/chips/wallet")
        uid = session.uid
        query = select(WalletEntry).where(WalletEntry.uid == uid)
        if "before" in params:
            query = query.where(WalletEntry.id < positive(params["before"]))
        async with sm()() as db:
            last = await db.scalar(select(Withdrawal).where(Withdrawal.uid == uid).order_by(Withdrawal.id.desc()).limit(1))
            entries = (await db.scalars(query.order_by(WalletEntry.id.desc()).limit(50))).all()
            projected = views.get(uid) if views else None
            row = (projected.points, projected.table) if projected else (await db.execute(
                select(User.points, TableBalance.points).outerjoin(TableBalance, TableBalance.uid == User.id)
                .where(User.id == uid)
            )).one()
        if views and uid in views:
            row = views[uid].points, views[uid].table
        body = dict(
            points=row[0], table_points=row[1] or 0, holding_limit=gameconfig.config.CHIP_HOLDING_LIMIT,
            withdrawal=view(last, session.nickname) if last and last.status in ("pending", "paid") else None,
            last_rejection=dict(amount=last.amount, reason=last.rejection_reason,
                                resolved_at=as_utc(last.resolved_at).isoformat())
            if last and last.status == "rejected" else None,
            entries=[dict(id=e.id, kind=e.kind, points=e.points, table_points=e.table_points,
                          amount=e.points - e.points_before + e.table_points - e.table_before,
                          reference=e.reference, created_at=as_utc(e.created_at).isoformat()) for e in entries],
        )
        return await run_cpu(seal_for_token, session.token, context, body)

    @router.post("/chips/withdraw")
    async def withdraw(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(sessions, req, now(), "/chips/withdraw")
        # 试运营只发积分。旧单仍可处理、确认，避免已有冻结无法解除。
        if gameconfig.OPERATION_MODE == "trial":
            raise HTTPException(403, "withdrawals disabled in trial")
        uid, key, amount = session.uid, client_id(params), positive(params.get("amount"))
        async with join_gate.for_uid(uid), sm().begin() as db:
            await require_supply(db)
            owner = await lock_account(db, uid)
            existing = await db.scalar(select(Withdrawal).where(Withdrawal.uid == uid, Withdrawal.client_id == key))
            if existing:
                if existing.amount != amount:
                    raise HTTPException(409, "client id reused")
                return seal_response(session, context, dict(id=existing.id, status=existing.status))
            if not owner or owner.name != session.name:
                raise HTTPException(401, "unauthorized")
            if in_room(uid) or await db.get(TableBalance, uid):
                raise HTTPException(409, "leave room first")
            if await db.scalar(active_withdrawal(uid)):
                raise HTTPException(409, "withdrawal active")
            if await db.scalar(active_grant(uid)):
                raise HTTPException(409, "grant pending")
            if amount > owner.points:
                raise HTTPException(409, "insufficient points")
            row = Withdrawal(uid=uid, client_id=key, amount=amount, created_at=datetime.fromtimestamp(now(), timezone.utc))
            db.add(row)
            await db.flush()
        return seal_response(session, context, dict(id=row.id, status=row.status))

    @router.post("/admin/withdrawals")
    async def withdrawals(req: SecureRequest) -> SecureResponse:
        session, context, _ = open_request(sessions, req, now(), "/admin/withdrawals")
        require_admin(session.name)
        async with sm()() as db:
            rows = (await db.execute(
                select(Withdrawal, User.nickname).join(User, User.id == Withdrawal.uid)
                .where(Withdrawal.status.in_(("pending", "paid"))).order_by(Withdrawal.id)
            )).all()
        return seal_response(session, context, {"withdrawals": [view(w, n) for w, n in rows]})

    @router.post("/admin/withdrawal")
    async def process(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(sessions, req, now(), "/admin/withdrawal")
        require_admin(session.name)
        wid, paid, reference = positive(params.get("id")), params.get("paid"), note(params.get("reference"))
        if not isinstance(paid, bool):
            raise HTTPException(400, "bad decision")
        status = "paid" if paid else "rejected"
        at = datetime.fromtimestamp(now(), timezone.utc)
        try:
            async with sm().begin() as db:
                supply = await require_supply(db, debit=True) if paid else None
                # 仅能操作未付款记录。并发重试只有一个 UPDATE 能命中，付款单号也只能核销一次。
                result = (await db.execute(
                    update(Withdrawal).where(Withdrawal.id == wid, Withdrawal.status == "pending")
                    .values(status=status, resolved_by=session.uid, resolved_at=at,
                            payment_reference=reference if paid else None,
                            rejection_reason=None if paid else reference)
                    .returning(Withdrawal.uid, Withdrawal.amount)
                )).first()
                if result is None:
                    raise HTTPException(409, "already resolved")
                uid, amount = result
                if paid:
                    after = await db.scalar(
                        update(User).where(User.id == uid, User.points >= amount)
                        .values(points=User.points - amount).returning(User.points)
                    )
                    if after is None or await db.get(TableBalance, uid):
                        raise HTTPException(409, "balance mismatch")
                    assert supply is not None
                    supply.withdrawn += amount
                    db.add(WalletEntry(uid=uid, actor_uid=session.uid, kind="withdrawal", reference=f"withdraw:{wid}",
                                       points_before=after + amount, points=after, table_before=0, table_points=0,
                                       created_at=at))
        except IntegrityError as exc:
            if "uq_withdrawal_payment" in str(exc.orig) or "withdrawal.payment_reference" in str(exc.orig):
                raise HTTPException(409, "payment already recorded") from exc
            raise
        return seal_response(session, context, {"status": status})

    @router.post("/chips/confirm")
    async def confirm(req: SecureRequest) -> SecureResponse:
        session, context, params = open_request(sessions, req, now(), "/chips/confirm")
        wid = positive(params.get("id"))
        async with sm().begin() as db:
            result = await db.execute(
                update(Withdrawal).where(Withdrawal.id == wid, Withdrawal.uid == session.uid, Withdrawal.status == "paid")
                .values(status="confirmed", confirmed_by=session.uid, confirmed_at=datetime.fromtimestamp(now(), timezone.utc))
            )
            if result.rowcount != 1:
                raise HTTPException(409, "no paid withdrawal")
        return seal_response(session, context, {"status": "confirmed"})

    return router
