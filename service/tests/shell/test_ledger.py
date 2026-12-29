"""真实 SQL 事务、独立的文件数据库和模拟崩溃。不连接开发库。"""
import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app import gameconfig
from app.core.commands import (
    BuyIn, GrantChips, LeaveRoom, PlayerAction, RoomCreate, SetUserStatus, SitDown, StartHand,
)
from app.core.enums import PlayerActionType as Act, UserStatus
from app.core.turn import hand_key, turn_id
from app.db.dm_records import DMWrite
from app.db.engine import make_engine
from app.db.models import (
    BalanceReceipt, ChipGrant, ChipRequest, DMMessage, HandParticipant, HandRecord, TableBalance, User, WalletEntry,
)
from app.db.reconciliation import reconcile
from app.shell.finance import LoadRoom
from app.shell.lifespan import DevShell
from tests.builders import DECK, T0
from tests.shell._fakes import drain, make_conn
from tests.shell.test_admin_chips import _Hub, _chips

START = gameconfig.DEV_START_POINTS
pytestmark = pytest.mark.usefixtures("dev_accounts")


async def _open(path):
    app = DevShell(make_engine(f"sqlite+aiosqlite:///{path}/test.db"))
    await app.setup()
    return app


async def _send(app, cmd):
    await asyncio.wait_for(app.gameloop.handle(cmd), timeout=4)


async def _seat(app, nick="alice", index=0, room="one", amount=5000):
    await _send(app, LoadRoom(nick, room, RoomCreate(10, 5000, 9), app.sessionmaker))
    await _send(app, SitDown(nick, index))
    await _send(app, BuyIn(nick, index, amount))
    await _send(app, SetUserStatus(nick, UserStatus.READY_TO_PLAY, index))
    assert app.world.rooms[room].seats[index].points == amount


async def _heads_up(app):
    await _seat(app)
    await _seat(app, "bob", 1)
    await _send(app, StartHand("alice", 0, T0, list(DECK)))
    assert app.world.rooms["one"].hand


async def _act(app, action, amount=None):
    hand = app.world.rooms["one"].hand
    actor = hand.players[hand.acting_position].nickname
    await _send(app, PlayerAction(origin=actor, action=action, turn_id=turn_id("one", hand), bet_amount=amount))


async def _funds(app, uid=1):
    async with app.sessionmaker() as db:
        balance = await db.get(TableBalance, uid)
        return (await db.get(User, uid)).points, balance.points if balance else 0


async def _count(app, table):
    async with app.sessionmaker() as db:
        return await db.scalar(select(func.count()).select_from(table))


async def _approved(app):
    async with app.sessionmaker.begin() as db:
        req = ChipRequest(uid=1, amount=70, status="issuing", resolved_by=2, created_at=T0, resolved_at=T0)
        db.add(req)
        await db.flush()
        return GrantChips(None, "alice", 1, 70, "bob", 2, req.id)


async def test_restart_before_first_deal_and_exactly_once_refund(tmp_path):
    app = await _open(tmp_path)
    await _seat(app)
    assert await _funds(app) == (START - 5000, 5000)
    await app.stop()  # 即使尚未主动退桌
    for _ in range(2):
        app = await _open(tmp_path)
        assert await _funds(app) == (START, 0)
        assert await _count(app, BalanceReceipt) == 2
        await app.stop()


async def test_restart_aborts_unfinished_hand_and_refunds_already_credited_legacy_grant(tmp_path):
    app = await _open(tmp_path)
    await _heads_up(app)
    await _act(app, Act.BET, 20)
    await _act(app, Act.CHECK)
    assert await _count(app, BalanceReceipt) == 2  # 未在每次行动写库
    # 旧版本已确认的桌内补码包含在最后持久化的桌额中，升级重启原额退回。
    async with app.sessionmaker.begin() as db:
        (await db.get(TableBalance, 1)).points += 70
        db.add(ChipGrant(grant_key="req:legacy", target_uid=1, admin_uid=2, room="one",
                         amount=70, applied="after_hand", created_at=T0))
    assert await _funds(app) == (START - 5000, 5070)
    await app.engine.dispose()  # 故意不执行 stop()
    app = await _open(tmp_path)
    assert await _funds(app) == (START + 70, 0)
    assert await _funds(app, 2) == (START, 0)
    assert await _count(app, HandRecord) == 0
    assert await _count(app, ChipGrant) == 1
    await app.stop()


async def test_hand_record_and_final_stacks_atomic_and_leave_refund(tmp_path):
    app = await _open(tmp_path)
    await _heads_up(app)
    await _act(app, Act.FOLD)
    assert await _count(app, HandRecord) == 1
    assert await _count(app, BalanceReceipt) == 3
    a, b = (s.points for s in app.world.rooms["one"].seats[:2])
    assert a + b == 10000 and a != b
    assert await _funds(app) == (START - 5000, a)
    await _send(app, LeaveRoom("alice"))
    assert await _funds(app) == (START - 5000 + a, 0)
    await app.engine.dispose()
    app = await _open(tmp_path)
    assert await _funds(app, 2) == (START - 5000 + b, 0)
    assert await _funds(app) == (START - 5000 + a, 0)
    await app.stop()


async def test_db_timeout_after_commit_reuses_receipt_without_publishing_twice(tmp_path, monkeypatch):
    app = await _open(tmp_path)
    original = app.balances.ledger.commit
    seen = []

    async def uncertain(batch):
        seen.append(batch.operation_id)
        committed = await original(batch)
        if len(seen) == 1:
            assert app.world.rooms["one"].seats[0].points == 0
            raise TimeoutError("lost acknowledgement")
        return committed

    monkeypatch.setattr(app.balances.ledger, "commit", uncertain)
    await _seat(app)
    assert len(seen) == 2 and seen[0] == seen[1]
    assert await _count(app, BalanceReceipt) == 1
    assert await _funds(app) == (START - 5000, 5000)
    assert not app.balances.file.pending
    await app.stop()


async def test_failed_hand_transaction_recovered_from_file_before_refunding(tmp_path, monkeypatch):
    app = await _open(tmp_path)
    await _heads_up(app)
    async def fail(db, hand):
        raise OSError("failure after balance changes")
    monkeypatch.setattr(app.balances.ledger.orm, "_insert_hand_record", fail)
    task = asyncio.create_task(_act(app, Act.FOLD))
    async with asyncio.timeout(3):
        while not app.balances.file.pending:
            await asyncio.sleep(0.01)
    assert app.balances.file.path.stat().st_mode & 0o077 == 0
    assert app.world.rooms["one"].hand is not None
    assert await _funds(app) == (START - 5000, 5000)
    assert await _count(app, HandRecord) == 0
    assert app.health()["balance_failures"] >= 1
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await app.engine.dispose()
    recovered = await _open(tmp_path)
    assert await _count(recovered, HandRecord) == 1
    assert sorted([(await _funds(recovered, uid))[0] for uid in (1, 2)]) == [START - 10, START + 10]
    assert not recovered.balances.file.path.exists()
    await recovered.stop()


@pytest.mark.parametrize("in_room", [False, True])
async def test_duplicate_grant_and_durable_delivery_in_two_rooms(tmp_path, in_room, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 70)
    app = await _open(tmp_path)
    if in_room:
        await _seat(app)
    await _seat(app, "bob", room="two")
    await _approved(app)
    cmd, = await app.balances.ledger.pending_grants()
    # 投递时旧昵称已被另一桌的玩家使用。入账、更新在房余额和推送都应按 UID。
    cmd = replace(cmd, target="bob")
    conn = make_conn("alice")
    _, conn.session = app.session_store.create("alice", "alice", 123.0, uid=1)
    app.conns.register(conn)
    await _send(app, cmd)
    await _send(app, cmd)
    assert [(m.id, m.outcome) for m in drain(conn) if m.type == "chip_request_closed"] == [(cmd.request_id, "approved")]
    assert not await app.balances.ledger.pending_grants()
    assert await _count(app, ChipGrant) == 1
    if not in_room:
        assert await _funds(app) == (START + 70, 0)
        await _seat(app)
        await _send(app, cmd)  # 已完成的重复补投不能影响后来入座的玩家
    assert app.world.rooms["one"].seats[0].points == 5000
    assert app.world.users["alice"].points == START + 70 - 5000
    assert await _funds(app) == (START + 70 - 5000, 5000)
    assert await _funds(app, 2) == (START - 5000, 5000)
    await app.stop()


async def test_only_hand_participants_can_bust(tmp_path):
    app = await _open(tmp_path)
    await _heads_up(app)
    await _send(app, LoadRoom("carol", "one", RoomCreate(10, 5000, 9), app.sessionmaker))
    await _send(app, SitDown("carol", 2))
    await _act(app, Act.FOLD)
    room = app.world.rooms["one"]
    assert room.seats[2].nickname == "carol" and not room.seats[2].points
    assert "carol" not in room.busted
    await app.stop()


async def test_ten_players_settle_interleaved_hands_on_two_tables(tmp_path):
    app = await _open(tmp_path)
    app.start()
    rooms = {"north": gameconfig.DEV_USERS[:5], "south": gameconfig.DEV_USERS[5:10]}
    try:
        for seat in range(5):
            for room, players in rooms.items():
                nick = players[seat]
                await app.inbox.offer(LoadRoom(nick, room, RoomCreate(10, 5000, 9), app.sessionmaker))
                await app.inbox.offer(SitDown(nick, seat))
                await app.inbox.offer(BuyIn(nick, seat, 5000))
                await app.inbox.offer(SetUserStatus(nick, UserStatus.READY_TO_PLAY, seat))
        for players in rooms.values():
            await app.inbox.offer(StartHand(players[0], 0, T0, list(DECK)))
        await asyncio.wait_for(app.inbox.join(), 5)
        await asyncio.wait_for(app.balances.journal.barrier(), 5)
        assert await _count(app, TableBalance) == 10
        assert await _count(app, BalanceReceipt) == 10
        for step in range(4):
            for room in rooms:
                hand = app.world.rooms[room].hand
                actor = hand.players[hand.acting_position].nickname
                cmd = PlayerAction(origin=actor, action=Act.FOLD, turn_id=turn_id(room, hand))
                assert await app.inbox.offer(cmd)
                assert not await app.inbox.offer(cmd)
            await asyncio.wait_for(app.inbox.join(), 5)
            await asyncio.wait_for(app.balances.journal.barrier(), 5)
            # 前三轮弃牌只影响内存，最后一轮两张桌各自结算一次。
            assert await _count(app, BalanceReceipt) == (12 if step == 3 else 10)
        assert await _count(app, HandRecord) == 2
        for room, players in rooms.items():
            assert app.world.rooms[room].hand is None
            assert sum(s.points for s in app.world.rooms[room].seats if s) == 25000
            for nick in players:
                await app.inbox.offer(LeaveRoom(nick))
        await asyncio.wait_for(app.inbox.join(), 5)
        await asyncio.wait_for(app.balances.journal.barrier(), 5)
        assert not app.world.rooms
        assert await _count(app, TableBalance) == 0
        async with app.sessionmaker() as db:
            for players in rooms.values():
                assert await db.scalar(select(func.sum(User.points)).where(User.nickname.in_(players))) == 5 * START
    finally:
        await app.stop()


async def test_join_rechecks_account_ownership_after_waiting(tmp_path):
    app = await _open(tmp_path)
    cmd = LoadRoom("alice", "one", RoomCreate(10, 5000, 9), app.sessionmaker, account="bob")
    with pytest.raises(ValueError, match="account unavailable"):
        await cmd.load()
    assert not app.world.users
    await app.stop()


async def test_cancellation_is_preserved_if_backup_disk_unavailable(tmp_path, monkeypatch, caplog):
    app = await _open(tmp_path)
    req = await _approved(app)
    entered = asyncio.Event()

    async def blocked(batch):
        entered.set()
        await asyncio.Event().wait()

    async def disk_full(batch):
        raise OSError("disk full")

    monkeypatch.setattr(app.balances.ledger, "commit", blocked)
    monkeypatch.setattr(app.balances.file, "save", disk_full)
    task = asyncio.create_task(app.gameloop.handle(req))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "cannot save unconfirmed settlement" in caplog.text
    assert await _funds(app) == (START, 0)
    assert len(await app.balances.ledger.pending_grants()) == 1
    await app.stop()


async def test_delayed_batch_replays_across_restart_without_blocking_ledger(tmp_path, monkeypatch):
    app = await _open(tmp_path)
    async def down(*args):
        raise OSError("deferred writes unavailable")
    monkeypatch.setattr(app.persistwriter._persister, "flush", down)
    app.persist.put(DMWrite(dedupe_key="t1", from_uid=1, to_uid=2, text="hello", created_at=T0))
    for _ in range(gameconfig.DB_WRITE_MAX_RETRY):
        await app.persistwriter.flush_once()
    assert not app.persist.is_empty()
    assert app.persistwriter.recovery.pending
    await _seat(app)
    assert await _funds(app) == (START - 5000, 5000)
    await app.engine.dispose()
    app = await _open(tmp_path)
    assert await _count(app, DMMessage) == 1
    assert not app.persistwriter.recovery.pending
    await app.stop()


async def test_health_and_delivered_after_restart(tmp_path):
    app = await _open(tmp_path)
    await _approved(app)
    await app.engine.dispose()  # 审批已提交，还没投递
    app = await _open(tmp_path)
    assert not app.health()["ready"]
    app.start()
    try:
        async with asyncio.timeout(3):
            while not await _count(app, ChipGrant):
                await asyncio.sleep(0.01)
        assert app.health()["ready"]
        assert await _funds(app) == (START + 70, 0)
    finally:
        await app.stop()
    assert not app.health()["ready"]


@pytest.mark.parametrize("mode", ["live", "trial"])
@pytest.mark.parametrize("direct", [False, True])
async def test_in_hand_grant_and_reserved_top_up_are_separate(tmp_path, monkeypatch, mode, direct):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", mode)
    monkeypatch.setattr(gameconfig.config, "TRIAL_INITIAL_POINTS", START)
    monkeypatch.setattr(gameconfig.config, "CHIP_ADMIN_NAME", "alice")
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 70)
    app = await _open(tmp_path)
    hub = _Hub()
    kwargs = dict(join_gate=app.balances.join_gate,
                  in_room=lambda uid: any(u.uid == uid for u in app.world.users.values()))
    bob = _chips(app.sessionmaker, hub, "bob", **kwargs)
    admin = _chips(app.sessionmaker, hub, "alice", **kwargs)
    try:
        issued = (await reconcile(app.sessionmaker)).issued
        await _seat(app)
        await _seat(app, "bob", 1, amount=4000)
        await _send(app, StartHand("alice", 0, T0, list(DECK)))
        hand = app.world.rooms["one"].hand
        player = next(p for p in hand.players if p.nickname == "bob")
        await _send(app, BuyIn("bob", 1, 100, expected_points=player.points, after_hand_id=hand_key("one", hand)))
        before = deepcopy(app.world.rooms["one"])
        assert next(p for p in before.hand.players if p.nickname == "bob").top_up_amount == 100
        # 盲注已从后手扣除，额度仍用锁入本手的完整 4,000，预约尚未扣分。
        assert (await bob("/chips/mine"))["grant_capacity"] == 70
        with pytest.raises(HTTPException, match="holding limit"):
            await bob("/chips/request", dict(amount=71))
        if direct:
            params = dict(uid=2, amount=70, reason="奖励", client_id="x" * 24)
            rid = (await admin("/admin/grant", params))["id"]
        else:
            rid = (await bob("/chips/request", dict(amount=70)))["id"]
            await admin("/admin/resolve", dict(id=rid, approve=True))
        [cmd] = hub.submitted
        assert (await bob("/chips/mine"))["issuing"]
        assert app.world.users["bob"].points == START - 4000
        await _send(app, cmd)
        await _send(app, cmd)
        if direct:
            assert (await admin("/admin/grant", params))["status"] == "approved"
        assert app.world.rooms["one"] == before
        balance = START - 4000 + 70
        assert app.world.users["bob"].points == balance
        assert await _funds(app, 2) == (balance, 4000)
        assert (await bob("/chips/mine"))["grant_capacity"] == 0
        await _act(app, Act.FOLD)
        async with app.sessionmaker() as db:
            grant = (await db.scalars(select(ChipGrant))).one()
            assert (grant.grant_key, grant.target_uid, grant.applied) == (f"req:{rid}", 2, "account")
            final = await db.scalar(select(HandParticipant.final_points).where(HandParticipant.uid == 2))
            rows = (await db.scalars(select(WalletEntry).where(WalletEntry.uid == 2)
                                     .order_by(WalletEntry.id.desc()).limit(3))).all()
            buy, settlement, credit = rows
            assert credit.kind == ("direct_grant" if direct else "grant")
            assert (credit.actor_uid, credit.reference) == (1, f"req:{rid}")
            assert credit.table_before == credit.table_points == 4000
            assert (credit.points_before, credit.points) == (balance - 70, balance)
            assert (settlement.kind, settlement.table_points) == ("settlement", final)
            assert (buy.kind, buy.points, buy.table_points) == ("BuyIn", balance - 100, final + 100)
        assert app.world.users["bob"].points == balance - 100
        assert await _funds(app, 2) == (balance - 100, final + 100)
        await _send(app, LeaveRoom("bob"))
        assert await _funds(app, 2) == (balance + final, 0)
        report = await reconcile(app.sessionmaker)
        assert report.ok and report.issued == issued + 70
    finally:
        await app.stop()


@pytest.mark.parametrize("leave", [False, True])
async def test_late_win_rejects_queued_grant_without_stalling_the_game(tmp_path, monkeypatch, leave):
    app = await _open(tmp_path)
    await _heads_up(app)
    hand = app.world.rooms["one"].hand
    winner = next(p for i, p in enumerate(hand.players) if i != hand.acting_position)
    uid = app.world.users[winner.nickname].uid
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 70)
    async with app.sessionmaker.begin() as db:
        row = ChipRequest(uid=uid, amount=70, status="issuing", resolved_by=2, created_at=T0, resolved_at=T0)
        db.add(row)
    grant, = await app.balances.ledger.pending_grants()
    await _act(app, Act.FOLD)
    if leave:
        await _send(app, LeaveRoom(winner.nickname))
    before = await _funds(app, uid)
    assert sum(before) > START
    await _send(app, grant)
    assert await _funds(app, uid) == before
    if not leave:
        assert app.world.users[winner.nickname].points == before[0]
    assert await _count(app, ChipGrant) == 0
    assert not await app.balances.ledger.pending_grants()
    async with app.sessionmaker() as db:
        assert (await db.get(ChipRequest, row.id)).status == "blocked"
    assert not app.balances.failure_count
    await app.stop()


async def test_hand_review_tracks_timeout_and_private_settlement(tmp_path):
    import json
    from app.core.commands import Timeout
    from app.db.models import HandAudit
    app = await _open(tmp_path)
    await _heads_up(app)
    hand = app.world.rooms["one"].hand
    actor = hand.players[hand.acting_position].nickname
    await _send(app, Timeout(None, actor, "one", hand.seq, hand.epoch))
    async with app.sessionmaker() as db:
        audit = (await db.scalars(select(HandAudit))).one()
        assert audit.build == gameconfig.BUILD_ID
        assert json.loads(audit.rules)["big_blind"] == 20
        action, = json.loads(audit.decisions)
        assert action["reason"] == "action_timeout" and action["action"] == "fold"
        assert action["uid"] == app.world.users[actor].uid and action["at"].endswith("+00:00")
        players = json.loads(audit.settlement)["players"]
        assert {p["uid"] for p in players} == {1, 2}
        assert sum(p["final"] - p["initial"] for p in players) == 0
        assert all(p["bounty"] == 0 for p in players)
        assert "hole_cards" not in audit.settlement
        flows = (await db.scalars(select(WalletEntry).where(WalletEntry.kind == "settlement"))).all()
        assert len(flows) == 2 and sum(e.table_points - e.table_before for e in flows) == 0
    await app.stop()


@pytest.mark.parametrize("withdraw_first", [True, False])
async def test_join_and_withdraw_serialized_through_restart(tmp_path, withdraw_first):
    app = await _open(tmp_path)
    gate = app.balances.join_gate
    bob = _chips(app.sessionmaker, _Hub(), "bob", join_gate=gate,
                 in_room=lambda uid: any(u.uid == uid for u in app.world.users.values()))
    intent = LoadRoom("bob", "one", RoomCreate(10, 5000, 9), app.sessionmaker, "bob", 2)
    async with gate.for_uid(2):
        jobs = [bob("/chips/withdraw", dict(amount=100, client_id="w" * 16)), _send(app, intent)]
        tasks = [asyncio.create_task(job) for job in (jobs if withdraw_first else jobs[::-1])]
        await asyncio.sleep(0)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    if withdraw_first:
        assert isinstance(results[0], dict) and results[1] is None
        assert "bob" not in app.world.users
        await app.stop()
        app = await _open(tmp_path)
        await _send(app, LoadRoom("bob", "one", RoomCreate(10, 5000, 9), app.sessionmaker, "bob", 2))
        assert "bob" not in app.world.users
    else:
        assert results[0] is None and isinstance(results[1], HTTPException) and results[1].status_code == 409
        assert "bob" in app.world.users
    await app.stop()


@pytest.mark.parametrize("first", ["join", "request", "direct"])
async def test_join_and_grant_races_are_serialized(tmp_path, first, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_ADMIN_NAME", "alice")
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 100)
    app = await _open(tmp_path)
    gate, hub = app.balances.join_gate, _Hub()
    kwargs = dict(join_gate=gate, in_room=lambda uid: any(u.uid == uid for u in app.world.users.values()))
    bob = _chips(app.sessionmaker, hub, "bob", **kwargs)
    admin = _chips(app.sessionmaker, hub, "alice", **kwargs)
    intent = LoadRoom("bob", "one", RoomCreate(10, 5000, 9), app.sessionmaker, "bob", 2)
    direct = dict(uid=2, amount=100, client_id="c" * 24, reason="test")
    async with gate.for_uid(2):
        submit = admin("/admin/grant", direct) if first == "direct" else bob("/chips/request", {"amount": 100})
        jobs = [submit, app.gameloop.handle(intent)]
        tasks = [asyncio.create_task(job) for job in (jobs[::-1] if first == "join" else jobs)]
        await asyncio.sleep(0)
    results = await asyncio.gather(*tasks)
    assert app.world.users["bob"].points == START
    if first != "direct":
        rid = results[1 if first == "join" else 0]["id"]
        await admin("/admin/resolve", dict(id=rid, approve=True))
    [grant] = hub.submitted
    await _send(app, grant)
    assert app.world.users["bob"].points == START + 100
    assert await _funds(app, 2) == (START + 100, 0)
    await app.stop()


async def test_pending_delivery_survives_restart_and_join(tmp_path, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", START + 70)
    app = await _open(tmp_path)
    await _approved(app)
    await app.engine.dispose()
    app = await _open(tmp_path)
    intent = LoadRoom("alice", "one", RoomCreate(10, 5000, 9), app.sessionmaker, "alice", 1)
    await _send(app, intent)
    assert app.world.users["alice"].points == START
    cmd, = await app.balances.ledger.pending_grants()
    await _send(app, cmd)
    await _send(app, intent)
    assert app.world.users["alice"].points == START + 70
    assert await _funds(app) == (START + 70, 0)
    await app.stop()


async def test_join_gate_is_per_uid_and_slow_same_account_can_retry(tmp_path):
    app = await _open(tmp_path)
    try:
        def intent(nick, uid):
            return LoadRoom(nick, "one", RoomCreate(10, 5000, 9), app.sessionmaker, nick, uid)
        async with app.balances.join_gate.for_uid(1):
            await asyncio.wait_for(app.gameloop.handle(intent("bob", 2)), 1)
            assert "bob" in app.world.users
            await asyncio.wait_for(app.gameloop.handle(intent("alice", 1)), 1)
            assert "alice" not in app.world.users
        await _send(app, intent("alice", 1))
        assert "alice" in app.world.users
    finally:
        await app.stop()
