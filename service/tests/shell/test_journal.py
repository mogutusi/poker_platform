"""阻塞数据库回写，观察牌局队列、恢复顺序、容量和幂等。"""
import asyncio
import logging

import pytest
from fastapi import HTTPException

from app import gameconfig
from app.core.commands import BuyIn, LeaveRoom, RoomCreate, SitDown
from app.core.enums import PlayerActionType
from app.db.models import BalanceReceipt, ChipGrant, HandRecord, TableBalance
from app.db.reconciliation import reconcile
from app.shell.finance import LoadRoom
from app.shell.logsetup import _LogBudget
from tests.shell.test_admin_chips import _Hub, _chips
from tests.shell.test_ledger import START, _act, _count, _funds, _heads_up, _open, _send

pytestmark = pytest.mark.usefixtures("dev_accounts")


def _join(app):
    return LoadRoom("alice", "one", RoomCreate(10, 5000, 9), app.sessionmaker, "alice", 1)


async def _block(app, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    original = app.balances.ledger.commit

    async def slow(batch):
        started.set()
        await release.wait()
        return await original(batch)

    monkeypatch.setattr(app.balances.ledger, "commit", slow)
    app.start()
    return started, release


async def test_publish_memory_then_flush_in_order_and_rejoin_before_ack(tmp_path, monkeypatch):
    app = await _open(tmp_path)
    writer = app.balances.journal
    started, release = await _block(app, monkeypatch)
    try:
        for cmd in (_join(app), SitDown("alice", 0), BuyIn("alice", 0, 5000)):
            await app.inbox.offer(cmd)
        await asyncio.wait_for(started.wait(), 3)
        await asyncio.wait_for(app.inbox.join(), 1)
        assert app.world.users["alice"].points == START - 5000
        assert writer.views[1].points == START - 5000 and writer.views[1].table == 5000
        assert await _funds(app) == (START, 0)
        assert app.health()["settlement_journal"]["records"] == 1
        assert all(not f.stat().st_mode & 0o077 for f in writer.directory.glob("*.txn"))
        await app.inbox.offer(LeaveRoom("alice"))
        await app.inbox.offer(_join(app))
        await asyncio.wait_for(app.inbox.join(), 2)
        assert app.world.users["alice"].points == START
        assert writer.views[1].table == 0
        assert len(writer.pending) == 2
        release.set()
        await asyncio.wait_for(writer.barrier(), 3)
        assert not writer.views and not list(writer.directory.glob("*.txn"))
        assert await _funds(app) == (START, 0)
        assert await _count(app, BalanceReceipt) == 2
        assert (await reconcile(app.sessionmaker)).ok
    finally:
        release.set()
        await app.stop()


async def test_table_grant_between_delayed_settlement_and_leave(tmp_path, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 70)
    monkeypatch.setattr(gameconfig.config, "JOURNAL_RETRY_MS", 10)
    app = await _open(tmp_path)
    writer = app.balances.journal
    commit = writer.ledger.commit
    attempts = []

    async def lose_grant_ack(batch):
        result = await commit(batch)
        if batch.grant:
            attempts.append(batch.operation_id)
            if len(attempts) == 1:
                raise TimeoutError("lost grant commit acknowledgment")
        return result

    monkeypatch.setattr(writer.ledger, "commit", lose_grant_ack)
    started, release = await _block(app, monkeypatch)
    try:
        await _heads_up(app)
        await asyncio.wait_for(started.wait(), 2)
        hand = app.world.rooms["one"].hand
        loser = hand.players[hand.acting_position].nickname
        winner = next(p.nickname for p in hand.players if p.nickname != loser)
        uid = app.world.users[winner].uid
        monkeypatch.setattr(gameconfig.config, "CHIP_ADMIN_NAME", loser)
        hub = _Hub()
        kwargs = dict(join_gate=app.balances.join_gate, in_room=lambda i: i in writer.views, views=writer.views)
        player = _chips(app.sessionmaker, hub, winner, **kwargs)
        admin = _chips(app.sessionmaker, hub, loser, **kwargs)
        rid = (await player("/chips/request", dict(amount=70)))["id"]
        await _act(app, PlayerActionType.FOLD)
        # 玩家赢下对手小盲。数据库里的两次买入和手牌都未写回，额度须按已确认的新桌额算。
        assert await _funds(app, uid) == (START, 0)
        assert writer.views[uid].table == 5010
        with pytest.raises(HTTPException, match="holding limit"):
            await admin("/admin/resolve", dict(id=rid, approve=True))
        await player("/chips/cancel")
        mine = await player("/chips/mine")
        target = next(p for p in (await admin("/admin/players"))["players"] if p["uid"] == uid)
        for data in (mine, target):
            assert data["in_room"] and data["points"] == START - 5000 and data["grant_capacity"] == 60
        await admin("/admin/grant", dict(uid=uid, amount=60, reason="test", client_id="k" * 24))
        [cmd] = hub.submitted
        # 不能先发分覆盖旧余额，也不能让此后的离桌退筹使用尚未发分的旧快照。
        for event in (cmd, cmd, LeaveRoom(winner)):
            await app.inbox.put(event)
        release.set()
        await asyncio.wait_for(app.inbox.join(), 4)
        await asyncio.wait_for(writer.barrier(), 4)
        assert len(attempts) >= 2 and attempts[0] == attempts[1]
        assert not writer.views and not writer.failures
        assert winner not in app.world.users
        assert await _funds(app, uid) == (START + 70, 0)
        assert await _count(app, ChipGrant) == 1
        assert (await reconcile(app.sessionmaker)).ok
    finally:
        release.set()
        await app.stop()
    app = await _open(tmp_path)
    try:
        assert await _funds(app, uid) == (START + 70, 0)
        assert not await app.balances.ledger.pending_grants()
        assert (await reconcile(app.sessionmaker)).ok
    finally:
        await app.stop()


async def test_restart_replays_hand_once_before_refunding_seats(tmp_path, monkeypatch):
    app = await _open(tmp_path)
    writer = app.balances.journal
    _, release = await _block(app, monkeypatch)
    try:
        await _heads_up(app)
        await _act(app, PlayerActionType.FOLD)
        assert app.world.rooms["one"].hand is None
        assert await _count(app, HandRecord) == 0
        assert len(writer.pending) == 3
        # 模拟首条已提交但还没来得及删掉成功回执对应的本地文件。
        await type(writer.ledger).commit(writer.ledger, writer.pending[0].batch)
        monkeypatch.setattr(gameconfig.config, "DB_DRAIN_TIMEOUT_MS", 50)
    finally:
        await app.stop()
        release.set()
    assert len(list(writer.directory.glob("*.txn"))) == 3
    monkeypatch.setattr(gameconfig.config, "BALANCE_JOURNAL_ENABLED", False)
    app = await _open(tmp_path)
    try:
        assert await _count(app, HandRecord) == 1
        assert await _count(app, TableBalance) == 0
        assert await _count(app, BalanceReceipt) == 5
        assert (await _funds(app, 1))[0] + (await _funds(app, 2))[0] == 2 * START
        assert (await reconcile(app.sessionmaker)).ok
        assert not list(writer.directory.glob("*.txn"))
    finally:
        await app.stop()


@pytest.mark.parametrize("setting", ["JOURNAL_MAX_RECORDS", "JOURNAL_MAX_PER_MINUTE", "JOURNAL_MAX_BYTES"])
async def test_journal_limits_pause_before_publication_then_resume(tmp_path, monkeypatch, setting):
    app = await _open(tmp_path)
    writer = app.balances.journal
    _, release = await _block(app, monkeypatch)
    monkeypatch.setattr(gameconfig.config, "JOURNAL_RETRY_MS", 10)
    try:
        await _send(app, _join(app))
        await _send(app, SitDown("alice", 0))
        await _send(app, BuyIn("alice", 0, 5000))
        saved = getattr(gameconfig.config, setting)
        monkeypatch.setattr(gameconfig.config, setting, writer.bytes * 3 // 2 if setting == "JOURNAL_MAX_BYTES" else 1)
        await app.inbox.offer(LeaveRoom("alice"))
        async with asyncio.timeout(2):
            while not writer.status()["stalled"]:
                await asyncio.sleep(0.01)
        assert not app.health()["ready"] and writer.status()["warning"]
        assert len(writer.pending) == 1 and "alice" in app.world.users
        monkeypatch.setattr(gameconfig.config, setting, saved)
        release.set()
        await asyncio.wait_for(app.inbox.join(), 3)
        await asyncio.wait_for(writer.barrier(), 3)
        assert not writer.pending and not app.world.users and app.health()["ready"]
    finally:
        release.set()
        await app.stop()


async def test_damaged_journal_blocks_startup_without_refund(tmp_path):
    app = await _open(tmp_path)
    path = app.balances.journal.directory / "00000000000000000001.txn"
    await app.stop()
    path.write_text("invalid")
    with pytest.raises(RuntimeError, match="Unreadable"):
        await _open(tmp_path)
    assert path.exists()


def test_limit_repeated_log_records_and_report_rate(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "LOG_MAX_PER_MINUTE", 2)
    budget = _LogBudget()
    entry = logging.makeLogRecord({"msg": "warning"})
    assert budget.filter(entry) is True and budget.filter(entry) is True
    assert budget.filter(entry).levelno == logging.CRITICAL
    assert budget.filter(entry) is False and budget.suppressed == 2
    budget.start -= 61
    assert budget.filter(entry) is True and budget.suppressed == 0


async def test_single_oversize_fails_visibly_without_publishing(tmp_path, monkeypatch):
    from app.shell.journal import JournalLimitError
    app = await _open(tmp_path)
    app.balances.buffered = True
    try:
        await _send(app, _join(app))
        await _send(app, SitDown("alice", 0))
        monkeypatch.setattr(gameconfig.config, "JOURNAL_MAX_BYTES", 8)
        with pytest.raises(JournalLimitError):
            await _send(app, BuyIn("alice", 0, 5000))
        assert app.world.users["alice"].points == START
        assert app.health()["settlement_journal"]["stalled"]
        assert not app.balances.journal.pending
    finally:
        await app.stop()
