"""关键写入的事务边界。普通行动不走这里，余额、牌谱和发放回执同进同出。"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.commands import GrantChips
from app.core.records import ChipGrantWrite, HandRecordWrite
from app.db.accounts import enabled
from app.db.models import BalanceReceipt, ChipRequest, DirectGrant, TableBalance, User, WalletEntry
from app.db.orm_persister import OrmPersister
from app.db.reconciliation import lock_supply
from app.db.wallet import active_withdrawal, grant_capacity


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
                # 只允许同一账户增量，保留已确认桌额（含本手锁筹）。排队期间的输赢
                # 可能改变可发额度，数据库事务内必须按实际余额重新检查。
                account = await db.scalar(select(User.points).where(
                    User.id == grant.target_uid, User.name.is_not(None), enabled()).with_for_update())
                held = await db.get(TableBalance, grant.target_uid)
                table = held.points if held else 0
                change = BalanceChange(grant.target_uid, table, table, grant.amount,
                                       account if batch.target_in_room else None)
                if (supply is None or account is None or batch.hand is not None
                        or grant.room or grant.applied != "account" or grant.credit
                        or grant.grant_key != f"req:{batch.request_id}"
                        or batch.target_in_room != bool(batch.room)
                        or (held and held.room != batch.room) or batch.changes != (change,)
                        or not 0 < grant.amount <= grant_capacity(account, table)
                        or await db.scalar(active_withdrawal(grant.target_uid))):
                    await db.execute(update(ChipRequest).where(ChipRequest.id == batch.request_id)
                                     .values(status="blocked"))
                    return None
                kind = "direct_grant" if await db.get(DirectGrant, batch.request_id) else "grant"
                reference = grant.grant_key
                await self.orm._insert_chip_grant(db, grant, from_ledger=True)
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
        if batch.grant:
            # 发分不能修改、创建或删除任何桌额。
            if c.table_before != c.table_after:
                raise ValueError("grant must not change table balance")
        elif c.table_after:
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
        # 仅手尾预约补码会在牌局结算里扣账户。余额仍一次写到最终值，流水则按先结算、
        # 再买入记录，让本手盈亏和下一手新增的筹码能分别核对。离桌退筹是正增量。
        table_before = c.table_before
        if batch.hand and c.account_delta < 0:
            settled = c.table_after + c.account_delta
            participants = [p for p in batch.hand.participants if p.uid == c.uid]
            if (kind != "settlement" or batch.hand.room != room or settled < 0
                    or len(participants) != 1 or participants[0].initial_points != c.table_before
                    or participants[0].final_points != settled):
                raise ValueError(f"top-up does not match hand record uid={c.uid}")
            db.add(WalletEntry(uid=c.uid, kind=kind, reference=reference, points_before=before, points=before,
                               table_before=table_before, table_points=settled, created_at=batch.created_at))
            table_before = settled
            kind = "BuyIn"
        actor = batch.grant.admin_uid if batch.grant else None
        if kind in ("BuyIn", "SetUserStatus", "LeaveRoom"):
            actor = c.uid
        db.add(WalletEntry(uid=c.uid, actor_uid=actor, kind=kind, reference=reference,
                           points_before=before, points=before + c.account_delta,
                           table_before=table_before, table_points=c.table_after, created_at=batch.created_at))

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
