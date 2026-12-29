"""关键写入的事务边界。普通行动不走这里，余额、牌谱和发放回执同进同出。"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.core.commands import GrantChips
from app.core.records import ChipGrantWrite, HandRecordWrite
from app.db.models import BalanceReceipt, ChipRequest, DirectGrant, TableBalance, User, WalletEntry
from app.db.orm_persister import OrmPersister
from app.db.reconciliation import lock_supply
from app.db.wallet import active_withdrawal, within_limit


@dataclass(frozen=True)
class BalanceChange:
    uid: int
    table_before: int
    table_after: int
    account_delta: int
    account_before: int | None = None  # 离线发放只做增量，不依赖过期的余额快照


@dataclass(frozen=True)
class Settlement:
    operation_id: str
    kind: str
    room: str
    created_at: datetime
    changes: tuple[BalanceChange, ...]
    hand: HandRecordWrite | None = None
    grant: ChipGrantWrite | None = None
    request_id: int | None = None
    target_in_room: bool = False  # 发放时由 GameLoop 按 UID 检查，包含无桌额的观战者


def _receipt(batch: Settlement) -> BalanceReceipt:
    changes = {"balances": [asdict(c) for c in batch.changes]}
    return BalanceReceipt(
        operation_id=batch.operation_id, room=batch.room, created_at=batch.created_at, kind=batch.kind,
        changes=json.dumps(dict(**changes, hand=batch.hand.dedupe_key if batch.hand else None, request=batch.request_id)),
    )


class Ledger:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions
        self.orm = OrmPersister(sessions)

    async def commit(self, batch: Settlement) -> bool | None:
        """True 允许发布。重复投递为 False，审批后持有量变化导致拒绝为 None。"""
        async with self.sessions.begin() as db:
            prior = await db.get(BalanceReceipt, batch.operation_id)
            if prior is not None:
                expected_receipt = _receipt(batch)
                if (prior.room != expected_receipt.room or prior.kind != expected_receipt.kind
                        or json.loads(prior.changes) != json.loads(expected_receipt.changes)):
                    raise ValueError("balance receipt differs from submitted operation")
                return True  # COMMIT 回包丢失后用原操作号重试
            kind, reference = batch.kind, batch.hand.dedupe_key if batch.hand else batch.operation_id
            if batch.grant:
                grant = batch.grant
                supply = await lock_supply(db)
                claimed = await db.execute(
                    update(ChipRequest)
                    .where(ChipRequest.id == batch.request_id, ChipRequest.status == "issuing",
                           ChipRequest.uid == grant.target_uid, ChipRequest.amount == grant.amount,
                           ChipRequest.resolved_by == grant.admin_uid)
                    .values(status="approved")
                )
                if claimed.rowcount != 1:
                    return False
                # 仅允许对大厅账户做单笔增量。旧版本遗留的已提交发放走上方回执或启动退桌，
                # 尚未提交的桌内发放不能重放到牌桌，也不能悄悄改成账户发放。
                if (gameconfig.OPERATION_MODE != "live" or supply is None
                        or batch.target_in_room or batch.room or grant.room or grant.applied != "account"
                        or await db.get(TableBalance, grant.target_uid) is not None
                        or not await within_limit(db, grant.target_uid, grant.amount)
                        or await db.scalar(active_withdrawal(grant.target_uid))):
                    await db.execute(update(ChipRequest).where(ChipRequest.id == batch.request_id)
                                     .values(status="blocked"))
                    return None
                kind = "direct_grant" if await db.get(DirectGrant, batch.request_id) else "grant"
                if batch.changes != (BalanceChange(grant.target_uid, 0, 0, grant.amount),):
                    raise ValueError("grant must credit only its target account")
                reference = grant.grant_key
                # credit=False，账户变化统一交给 _apply_change，防止二次加分。
                if grant.credit:
                    raise ValueError("use BalanceChange for ledger credits")
                await self.orm._insert_chip_grant(db, grant)
                supply.issued += grant.amount

            expected = batch.grant.amount if batch.grant else 0
            if sum(c.account_delta + c.table_after - c.table_before for c in batch.changes) != expected:
                raise ValueError("chip conservation check failed")
            for change in batch.changes:
                await self._apply_change(db, batch, change, kind, reference)
            if batch.hand:
                await self.orm._insert_hand_record(db, batch.hand)
            db.add(_receipt(batch))
        return True

    @staticmethod
    async def _apply_change(db: AsyncSession, batch: Settlement, c: BalanceChange, kind: str, reference: str) -> None:
        room = batch.room
        held = await db.get(TableBalance, c.uid)
        if (held.points if held else 0) != c.table_before or (held and held.room != room):
            raise ValueError(f"table balance mismatch uid={c.uid}")
        if c.table_after < 0:
            raise ValueError(f"negative table balance uid={c.uid}")
        if c.table_after:
            if held:
                held.points = c.table_after
            else:
                db.add(TableBalance(uid=c.uid, room=room, points=c.table_after))
        elif held:
            await db.delete(held)
        before = c.account_before
        if c.account_delta:
            stmt = update(User).where(User.id == c.uid, User.points + c.account_delta >= 0)
            if c.account_before is not None:
                stmt = stmt.where(User.points == c.account_before)
            after = await db.scalar(stmt.values(points=User.points + c.account_delta).returning(User.points))
            if after is None:
                raise ValueError(f"account balance mismatch uid={c.uid}")
            before = after - c.account_delta
        if not c.account_delta:
            actual = await db.scalar(select(User.points).where(User.id == c.uid))
            if before is not None and actual != before:
                raise ValueError(f"account balance mismatch uid={c.uid}")
            before = actual
        if before is None:
            raise ValueError(f"unknown balance uid={c.uid}")
        actor = batch.grant.admin_uid if batch.grant else None
        if kind in ("BuyIn", "SetUserStatus", "LeaveRoom"):
            actor = c.uid
        db.add(WalletEntry(uid=c.uid, actor_uid=actor, kind=kind, reference=reference,
                           points_before=before, points=before + c.account_delta,
                           table_before=c.table_before, table_points=c.table_after, created_at=batch.created_at))

    async def refund_tables(self) -> int:
        # 牌桌只存在于一个进程内。启动时先补交未完成的结算，再退还最近确认的桌额。
        async with self.sessions.begin() as db:
            rows = (await db.scalars(select(TableBalance).with_for_update())).all()
            for row in rows:
                change = BalanceChange(row.uid, row.points, 0, row.points)
                batch = Settlement(
                    uuid4().hex, "restart_refund", row.room, datetime.now(timezone.utc), (change,),
                )
                await self._apply_change(db, batch, change, batch.kind, batch.operation_id)
                db.add(_receipt(batch))
            return len(rows)

    async def pending_grants(self) -> list[GrantChips]:
        # issuing 本身就是持久任务，避免另设一套 broker。重启或投递失败时按不可变 uid 重新取昵称。
        from sqlalchemy.orm import aliased
        admin = aliased(User)
        async with self.sessions() as db:
            rows = (await db.execute(
                select(ChipRequest, User.nickname, admin.nickname, User.name)
                .join(User, User.id == ChipRequest.uid)
                .join(admin, admin.id == ChipRequest.resolved_by)
                .where(ChipRequest.status == "issuing").order_by(ChipRequest.id).limit(64)
            )).all()
            return [
                GrantChips(origin=None, target=target, target_uid=req.uid, amount=req.amount,
                           admin=by, admin_uid=req.resolved_by, request_id=req.id, target_account=account)
                for req, target, by, account in rows
            ]
