"""手尾补码与牌局结算共用一笔事务，钱包流水分别记账。"""
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.core.records import HandRecordWrite, ParticipantWrite
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.ledger import BalanceChange, Ledger, Settlement
from app.db.models import BalanceReceipt, HandParticipant, HandRecord, TableBalance, User, WalletEntry
from app.shell.finance import BalanceWriter


@pytest.fixture
async def ledger(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/topup.db")
    try:
        await create_all(engine)
        sessions = make_sessionmaker(engine)
        async with sessions.begin() as db:
            db.add_all([User(id=i, nickname=f"p{i}", points=1000) for i in (1, 2)])
            await db.flush()
            db.add_all([TableBalance(uid=i, room="one", points=100) for i in (1, 2)])
        yield Ledger(sessions)
    finally:
        await engine.dispose()


def _batch(loss=25):
    # 1 号输掉 loss 再补回 25，2 号赢下底池后同时离桌。
    now = datetime.now(timezone.utc)
    hand = HandRecordWrite("one:1", "one", now, 2 * loss, (
        ParticipantWrite(1, 100, 100 - loss), ParticipantWrite(2, 100, 100 + loss),
    ), end_time=now)
    return Settlement("op1", "settlement", "one", now, (
        BalanceChange(1, 100, 100 - loss + 25, -25, 1000),
        BalanceChange(2, 100, 0, 100 + loss, 1000),
    ), hand)


@pytest.mark.parametrize("loss", [25, 100])
async def test_topup_and_departure_split_once_even_on_retry(ledger, loss):
    batch = _batch(loss)
    assert await ledger.commit(batch)
    assert await ledger.commit(batch)  # 模拟提交成功后回包丢失
    async with ledger.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(BalanceReceipt)) == 1
        assert await db.scalar(select(HandParticipant.final_points).where(HandParticipant.uid == 1)) == 100 - loss
        assert (await db.get(TableBalance, 1)).points == 125 - loss
        assert await db.get(TableBalance, 2) is None
        assert (await db.get(User, 1)).points == 975
        assert (await db.get(User, 2)).points == 1100 + loss
        rows = (await db.scalars(select(WalletEntry).order_by(WalletEntry.uid, WalletEntry.id))).all()
        assert [(r.uid, r.kind, r.actor_uid, r.points_before, r.points, r.table_before, r.table_points)
                for r in rows] == [
            (1, "settlement", None, 1000, 1000, 100, 100 - loss),
            (1, "BuyIn", 1, 1000, 975, 100 - loss, 125 - loss),
            (2, "settlement", None, 1000, 1100 + loss, 100, 0),
        ]
        assert {r.reference for r in rows} == {"one:1"}
        assert sum(r.points + r.table_points - r.points_before - r.table_before for r in rows) == 0


async def test_topup_rejects_unbalanced_or_inconsistent_amounts(ledger):
    batch = _batch()
    first, second = batch.changes
    with pytest.raises(ValueError, match="conservation"):
        await ledger.commit(replace(batch, changes=(replace(first, account_delta=-24), second)))
    # 整桌仍然守恒，但把两人的结算额各错记一分，不能靠补码掩盖。
    wrong = (replace(first, table_after=101), replace(second, account_delta=124))
    with pytest.raises(ValueError, match="top-up"):
        await ledger.commit(replace(batch, changes=wrong))
    async with ledger.sessions() as db:
        assert await db.get(BalanceReceipt, "op1") is None
        assert await db.scalar(select(WalletEntry.id)) is None
        assert (await db.get(User, 1)).points == 1000
        assert (await db.get(TableBalance, 1)).points == 100


async def test_topup_rolls_back_with_hand_then_recovers_and_refunds_once(ledger, tmp_path, monkeypatch):
    batch = _batch(100)

    async def fail(db, hand):
        await db.flush()  # 钱包流水已写入事务，此时牌谱失败仍须整批回滚
        raise OSError("hand write failed")

    with monkeypatch.context() as patch:
        patch.setattr(ledger.orm, "_insert_hand_record", fail)
        with pytest.raises(OSError, match="hand write failed"):
            await ledger.commit(batch)
    async with ledger.sessions() as db:
        assert await db.scalar(select(WalletEntry.id)) is None
        assert await db.scalar(select(HandRecord.id)) is None
        assert await db.get(BalanceReceipt, "op1") is None
        for uid in (1, 2):
            assert (await db.get(User, uid)).points == 1000
            assert (await db.get(TableBalance, uid)).points == 100

    # 重启先补交原事务，再退还桌额。即使再次重放原恢复文件，也不会重扣或多退。
    for _ in range(2):
        await BalanceWriter(ledger, tmp_path).file.save(batch)
        await BalanceWriter(ledger, tmp_path).recover()
    async with ledger.sessions() as db:
        assert await db.scalar(select(TableBalance.uid)) is None
        assert (await db.get(User, 1)).points == 1000
        assert (await db.get(User, 2)).points == 1200
        assert await db.scalar(select(func.count()).select_from(HandRecord)) == 1
        assert await db.scalar(select(func.count()).select_from(WalletEntry)) == 4
