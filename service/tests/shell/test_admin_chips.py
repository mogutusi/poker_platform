"""0115 管理员加筹码:shell 身份防护、账本落库(幂等)、/admin/grants 只给管理员看。"""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.pool import StaticPool

from app import gameconfig
from tests.rest._sealed import call as sealed_call
from app.shell.account_locks import AccountLocks
from app.auth.session import SessionStore
from app.core.commands import GrantChips
from app.core.records import ChipGrantWrite
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.ledger import Ledger
from app.db.models import ChipGrant, User
from app.db.orm_persister import OrmPersister
from app.db.reconciliation import initialize_supply
from app.rest.admin import make_admin_router
from app.wire import client as wire_client
from tests.shell._fakes import drain, make_conn

T = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _admin_is_yang(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_ADMIN_NAME", "yang")


def test_merge_shown_cards():
    from app.db.orm_persister import merge_shown

    assert merge_shown("As??", "??Kd") == "AsKd"
    assert merge_shown("As??", "As??") == "As??"
    assert merge_shown("", "??Kd") == "??Kd"


# ── 账本落库 ──
async def _db():
    engine = make_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    await create_all(engine)
    sm = make_sessionmaker(engine)
    async with sm() as s:
        async with s.begin():
            s.add(User(id=1, nickname="yang", points=0, name="yang"))
            s.add(User(id=2, nickname="bob", points=0, name="bob"))
            s.add(User(id=3, nickname="carol", points=0, name="carol"))
    await initialize_supply(sm)
    return sm


def _grant(key, target=2, amount=200, applied="seat", at=T):
    return ChipGrantWrite(admin_uid=1, target_uid=target, amount=amount, room="" if applied == "account" else "r1", applied=applied, grant_key=key, created_at=at)


async def test_grant_is_logged_once_even_if_replayed():
    sm = await _db()
    p = OrmPersister(sm)
    await p.flush({}, [_grant("g1")])
    await p.flush({}, [_grant("g1")])  # 重放(drain / 崩溃后)不重复记账
    async with sm() as s:
        assert await s.scalar(select(func.count()).select_from(ChipGrant)) == 1
        row = (await s.execute(select(ChipGrant))).scalar_one()
        assert (row.admin_uid, row.target_uid, row.amount, row.applied) == (1, 2, 200, "seat")


async def test_legacy_deferred_credit_cannot_bypass_ledger():
    sm = await _db()
    p = OrmPersister(sm)
    g = ChipGrantWrite(admin_uid=1, target_uid=2, amount=300, room="", applied="account", grant_key="req:5", created_at=T, credit=True)
    with pytest.raises(ValueError, match="manual review"):
        await p.flush({}, [g])
    async with sm() as s:
        assert (await s.get(User, 2)).points == 0


async def test_unstamped_grant_is_a_bug():
    sm = await _db()
    with pytest.raises(Exception):
        await OrmPersister(sm).flush({}, [_grant("")])


# ── /admin/grants ──
def _call(sm, store, sid, session, params=None, seq=1):
    router = make_admin_router(lambda: sm, store, now=lambda: 1_000_000.0)
    ep = next(r.endpoint for r in router.routes if getattr(r, "path", None) == "/admin/grants")
    return sealed_call("/admin/grants", ep, sid, session, params or {}, seq)


async def test_ledger_lists_newest_first_with_totals():
    sm = await _db()
    await OrmPersister(sm).flush(
        {}, [_grant("a", amount=200), _grant("b", target=3, amount=500, applied="after_hand"), _grant("c", amount=100)]
    )
    store = SessionStore(3600)
    sid, session = store.create("yang", "yang", 1_000_000.0, uid=1)
    data = await _call(sm, store, sid, session)
    assert [(g["nickname"], g["amount"]) for g in data["grants"]] == [("bob", 100), ("carol", 500), ("bob", 200)]
    assert data["grants"][0]["admin"] == "yang"
    assert {t["nickname"]: (t["total"], t["count"]) for t in data["totals"]} == {"carol": (500, 1), "bob": (300, 2)}


async def test_ledger_is_admin_only():
    sm = await _db()
    store = SessionStore(3600)
    sid, session = store.create("bob", "bob", 1_000_000.0, uid=2)
    with pytest.raises(HTTPException) as e:
        await _call(sm, store, sid, session)
    assert e.value.status_code == 403


# ── 只开一张桌(0116)──
async def test_only_room_refuses_other_tables(monkeypatch):
    from app.shell.receiver import _frame_to_command

    monkeypatch.setattr(gameconfig.config, "ONLY_ROOM", "dev")
    conn = make_conn("bob")
    # 被拒发生在读 DB 之前,其余依赖用不到
    out = await _frame_to_command(conn, '{"type":"join_room","room":"ghost"}', None, None, None, None)  # type: ignore[arg-type]
    assert out is None
    assert [e.code.value for e in drain(conn)] == ["TABLE_CLOSED"]


# ── 加筹码申请 REST(0117)──
from app.rest.chips import make_chips_router  # noqa: E402


class _Hub:
    def __init__(self) -> None:
        self.pushed: list[tuple[str, object]] = []
        self.submitted: list[object] = []


def _chips(sm, hub, nick, *, nickname=None, in_room=lambda uid: False, join_gate=None, views=None):
    store = SessionStore(3600)
    sid, session = store.create(nick, nickname or nick, 1_000_000.0, uid={"yang": 1, "alice": 1, "bob": 2, "carol": 3}[nick])
    router = make_chips_router(
        lambda: sm, store, notify=lambda n, m: hub.pushed.append((n, m)), submit=hub.submitted.append, now=lambda: 1_000_000.0,
        join_gate=join_gate or AccountLocks(), in_room=in_room, views=views,
    )
    eps = {r.path: r.endpoint for r in router.routes}

    async def call(path, params=None, seq=[0]):
        seq[0] += 1
        return await sealed_call(path, eps[path], sid, session, params or {}, seq[0])

    return call


async def test_request_approve_flow_from_the_lobby():
    sm = await _db()
    hub = _Hub()
    bob = _chips(sm, hub, "bob")
    yang = _chips(sm, hub, "yang")
    rid = (await bob("/chips/request", {"amount": 200}))["id"]
    assert (await bob("/chips/mine"))["pending"] == {"id": rid, "amount": 200}
    assert {n for n, _ in hub.pushed} == {"bob", "yang"}  # 申请人 + 管理员
    with pytest.raises(HTTPException) as e:
        await bob("/chips/request", {"amount": 50})  # 一人一张
    assert e.value.status_code == 409
    listed = (await yang("/admin/requests"))["requests"]
    assert [(r["nickname"], r["amount"]) for r in listed] == [("bob", 200)]
    assert (await yang("/admin/resolve", {"id": rid, "approve": True}))["status"] == "approved"
    g = hub.submitted[0]
    assert isinstance(g, GrantChips) and (g.target, g.target_uid, g.amount, g.admin, g.request_id) == ("bob", 2, 200, "yang", rid)
    with pytest.raises(HTTPException) as e:
        await yang("/admin/resolve", {"id": rid, "approve": True})  # 处理过了:不会加第二次
    assert e.value.status_code == 409 and len(hub.submitted) == 1
    assert (await bob("/chips/mine"))["pending"] is None


async def test_reject_and_cancel_do_not_grant():
    sm = await _db()
    hub = _Hub()
    bob = _chips(sm, hub, "bob")
    yang = _chips(sm, hub, "yang")
    rid = (await bob("/chips/request", {"amount": 200}))["id"]
    await yang("/admin/resolve", {"id": rid, "approve": False})
    await bob("/chips/request", {"amount": 100})
    await bob("/chips/cancel")
    assert hub.submitted == [] and (await yang("/admin/requests"))["requests"] == []
    outcomes = [m.outcome for _, m in hub.pushed if hasattr(m, "outcome")]
    assert "rejected" in outcomes and "cancelled" in outcomes


async def test_failed_approval_commit_never_delivers():
    sm = await _db()
    hub = _Hub()
    bob, yang = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    rid = (await bob("/chips/request", {"amount": 70}))["id"]
    hub.pushed.clear()

    def fail_commit(connection):
        raise RuntimeError("failed approval")

    event.listen(sm.kw["bind"].sync_engine, "commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="failed approval"):
        await yang("/admin/resolve", {"id": rid, "approve": True})
    assert not hub.submitted and not hub.pushed
    assert not await Ledger(sm).pending_grants()
    assert (await bob("/chips/mine"))["pending"]["id"] == rid


async def test_full_inbox_leaves_durable_approval_and_no_premature_notification():
    class FullQueue(list):
        def append(self, cmd):
            raise asyncio.QueueFull

    sm = await _db()
    hub = _Hub()
    hub.submitted = FullQueue()
    bob, yang = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    rid = (await bob("/chips/request", {"amount": 70}))["id"]
    hub.pushed.clear()
    assert (await yang("/admin/resolve", {"id": rid, "approve": True}))["status"] == "approved"
    delivery, = await Ledger(sm).pending_grants()
    assert delivery.target_uid == 2 and delivery.request_id == rid and delivery.amount == 70
    assert not hub.pushed


@pytest.mark.parametrize("room", ["", " ", "x ", " x", "a\0b", "x" * 65])
def test_invalid_room_names_rejected_before_queue(room):
    with pytest.raises(ValueError):
        wire_client.JoinRoom(room=room)


def test_room_limits_match_config_and_protocol():
    room = "桌" * 64
    assert wire_client.JoinRoom(room=room).room == room
    assert gameconfig.GameConfig(ONLY_ROOM=f"{room}, two").allowed_rooms == (room, "two")
    for invalid in (",", " ", "one,,two", room + "x"):
        with pytest.raises(ValueError):
            gameconfig.GameConfig(ONLY_ROOM=invalid)


async def test_existing_unversioned_dev_database_gets_pending_index():
    from sqlalchemy import inspect

    sm = await _db()
    engine = sm.kw["bind"]
    async with engine.begin() as db:
        await db.exec_driver_sql("DROP INDEX uq_chiprequest_pending_uid")
    await create_all(engine)
    async with engine.connect() as db:
        assert await db.run_sync(lambda c: inspect(c).has_index("chiprequest", "uq_chiprequest_pending_uid"))
    await engine.dispose()


async def test_versioned_database_requires_upgrade_before_bootstrap():
    from sqlalchemy import inspect

    engine = make_engine("sqlite+aiosqlite://")
    async with engine.begin() as db:
        await db.exec_driver_sql("CREATE TABLE alembic_version (version_num TEXT)")
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        await create_all(engine)
    async with engine.connect() as db:
        assert await db.run_sync(lambda c: inspect(c).get_table_names()) == ["alembic_version"]
    await engine.dispose()


async def test_only_admin_can_list_or_resolve_and_amount_is_checked():
    sm = await _db()
    hub = _Hub()
    bob = _chips(sm, hub, "bob")
    for path, params in (("/admin/requests", {}), ("/admin/resolve", {"id": 1, "approve": True})):
        with pytest.raises(HTTPException) as e:
            await bob(path, params)
        assert e.value.status_code == 403
    for bad in (0, -1, 1_000_001, "200", True):
        with pytest.raises(HTTPException) as e:
            await bob("/chips/request", {"amount": bad})
        assert e.value.status_code == 400

# ── 身份、直发、提现、额度 ──

async def test_role_uses_login_name_only():
    sm, hub = await _db(), _Hub()
    owner = _chips(sm, hub, "yang", nickname="whatever")
    fake = _chips(sm, hub, "bob", nickname="yang")
    assert (await owner("/admin/requests"))["requests"] == []
    for path in ("/admin/requests", "/admin/resolve", "/admin/players", "/admin/grant",
                 "/admin/withdrawal", "/admin/withdrawals"):
        with pytest.raises(HTTPException) as e:
            await fake(path)
        assert e.value.status_code == 403
    rid = (await owner("/chips/request", {"amount": 70}))["id"]
    await owner("/admin/resolve", {"id": rid, "approve": True})
    assert hub.submitted[0].admin_uid == hub.submitted[0].target_uid == 1


@pytest.mark.parametrize("held", [0, 100])
async def test_in_room_grants_include_watchers_and_count_locked_chips(held, monkeypatch):
    from app.db.models import TableBalance
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", 1_000)
    sm, hub = await _db(), _Hub()
    present = {1, 2}
    bob = _chips(sm, hub, "bob", in_room=present.__contains__)
    owner = _chips(sm, hub, "yang", in_room=present.__contains__)
    if held:
        async with sm.begin() as db:
            db.add(TableBalance(uid=2, points=held, room="r"))
    capacity = 1_000 - held
    mine = await bob("/chips/mine")
    assert mine["in_room"] and mine["points"] == 0
    assert (mine["holding_limit"], mine["grant_capacity"]) == (1_000, capacity)
    players = (await owner("/admin/players"))["players"]
    assert [p["uid"] for p in players] == [2, 3]
    assert players[0]["in_room"] and players[0]["grant_capacity"] == capacity
    assert not players[1]["in_room"]
    direct = dict(uid=2, amount=capacity + 1, reason="test", client_id="c" * 24)
    with pytest.raises(HTTPException, match="holding limit"):
        await bob("/chips/request", dict(amount=capacity + 1))
    with pytest.raises(HTTPException, match="holding limit"):
        await owner("/admin/grant", direct)
    await bob("/chips/request", dict(amount=capacity))
    assert [p["uid"] for p in (await owner("/admin/players"))["players"]] == [3]
    with pytest.raises(HTTPException, match="pending"):
        await owner("/admin/grant", {**direct, "amount": capacity})
    await bob("/chips/cancel")
    await owner("/admin/grant", {**direct, "amount": capacity})
    [cmd] = hub.submitted
    assert (cmd.target_uid, cmd.amount) == (2, capacity)


async def test_holdings_cap_checks_account_at_request_and_approval(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "CHIP_HOLDING_LIMIT", 100_000)
    sm, hub = await _db(), _Hub()
    async with sm.begin() as db:
        (await db.get(User, 2)).points = 99_000
    bob = _chips(sm, hub, "bob")
    owner = _chips(sm, hub, "yang", in_room=lambda uid: uid == 1)
    assert (await bob("/chips/mine"))["grant_capacity"] == 1000
    with pytest.raises(HTTPException, match="holding limit"):
        await bob("/chips/request", dict(amount=1001))
    rid = (await bob("/chips/request", dict(amount=1000)))["id"]
    direct = dict(uid=2, amount=100, reason="payment", client_id="c" * 24)
    with pytest.raises(HTTPException, match="pending"):
        await owner("/admin/grant", direct)
    async with sm.begin() as db:
        (await db.get(User, 2)).points += 1
    with pytest.raises(HTTPException, match="holding limit"):
        await owner("/admin/resolve", {"id": rid, "approve": True})
    async with sm.begin() as db:
        (await db.get(User, 2)).points -= 1
    await owner("/admin/resolve", {"id": rid, "approve": True})
    mine = await bob("/chips/mine")
    assert mine["pending"] is None and mine["issuing"] and not mine["in_room"]
    with pytest.raises(HTTPException, match="pending"):
        await owner("/admin/grant", direct)


async def test_direct_grant_retries_only_once_and_is_audited():
    from app.db.ledger import BalanceChange, Settlement
    from app.db.models import DirectGrant, WalletEntry
    sm, hub = await _db(), _Hub()
    bob, owner = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    params = dict(uid=2, amount=900, reason="payment-81", client_id="a" * 24)
    with pytest.raises(HTTPException, match="own account"):
        await owner("/admin/grant", {**params, "uid": 1})
    first = await owner("/admin/grant", params)
    assert await owner("/admin/grant", params) == first
    with pytest.raises(HTTPException, match="client id reused"):
        await owner("/admin/grant", {**params, "amount": 1})
    assert len(hub.submitted) == 1
    with pytest.raises(HTTPException, match="grant pending"):
        await bob("/chips/withdraw", dict(amount=1, client_id="x" * 16))
    rid = first["id"]
    batch = Settlement("test_direct", "GrantChips", "", T, (BalanceChange(2, 0, 0, 900),),
                       grant=_grant(f"req:{rid}", amount=900, applied="account"), request_id=rid)
    assert await Ledger(sm).commit(batch)
    assert await Ledger(sm).commit(batch)
    assert (await owner("/admin/grant", params))["status"] == "approved"
    async with sm() as db:
        assert (await db.get(DirectGrant, rid)).reason == "payment-81"
        e = (await db.scalars(select(WalletEntry))).one()
        assert (e.uid, e.actor_uid, e.points_before, e.points, e.kind) == (2, 1, 0, 900, "direct_grant")
    assert (await bob("/chips/wallet"))["entries"][0]["amount"] == 900
    assert (await owner("/chips/wallet", {"uid": 2}))["entries"] == []


async def test_withdrawal_freezes_until_owner_confirms_and_debits_only_once():
    from app.db.models import Withdrawal
    sm, hub = await _db(), _Hub()
    async with sm.begin() as db:
        (await db.get(User, 2)).points = 1200
    bob, owner = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    params = dict(amount=700, client_id="x" * 16)
    in_room = _chips(sm, hub, "bob", in_room=lambda uid: True)
    with pytest.raises(HTTPException, match="leave room"):
        await in_room("/chips/withdraw", params)
    with pytest.raises(HTTPException, match="insufficient"):
        await bob("/chips/withdraw", {**params, "amount": 1201})
    first = await bob("/chips/withdraw", params)
    assert await bob("/chips/withdraw", params) == first
    wid = first["id"]
    assert (await bob("/chips/mine"))["withdrawal"]["amount"] == 700
    assert (await owner("/admin/withdrawals"))["withdrawals"][0]["uid"] == 2
    paid = dict(id=wid, paid=True, reference="transfer-1")
    with pytest.raises(HTTPException, match="no paid"):
        await bob("/chips/confirm", {"id": wid})
    for status, balance in (("pending", 1200), ("paid", 500)):
        w = await bob("/chips/wallet")
        assert w["points"] == balance and w["withdrawal"]["status"] == status
        with pytest.raises(HTTPException, match="withdrawal active"):
            await bob("/chips/withdraw", dict(amount=1, client_id="z" * 16))
        with pytest.raises(HTTPException, match="withdrawal active"):
            await bob("/chips/request", dict(amount=1))
        with pytest.raises(HTTPException, match="withdrawal active"):
            await owner("/admin/grant", dict(uid=2, amount=1, client_id="g" * 16, reason="test"))
        if status == "pending":
            assert (await owner("/admin/withdrawal", paid))["status"] == "paid"
    with pytest.raises(HTTPException, match="already resolved"):
        await owner("/admin/withdrawal", paid)
    with pytest.raises(HTTPException, match="no paid"):
        await owner("/chips/confirm", {"id": wid})
    await bob("/chips/confirm", {"id": wid})
    with pytest.raises(HTTPException, match="no paid"):
        await bob("/chips/confirm", {"id": wid})
    w = await bob("/chips/wallet")
    assert w["points"] == 500 and w["withdrawal"] is None
    assert [e["amount"] for e in w["entries"]] == [-700]
    async with sm() as db:
        row = await db.get(Withdrawal, wid)
        assert (row.status, row.resolved_by, row.confirmed_by) == ("confirmed", 1, 2)
        assert row.confirmed_at and row.payment_reference == "transfer-1"
    second = await bob("/chips/withdraw", dict(amount=50, client_id="m" * 16))
    with pytest.raises(HTTPException, match="payment already recorded"):
        await owner("/admin/withdrawal", {**paid, "id": second["id"]})
    await owner("/admin/withdrawal", dict(id=second["id"], paid=False, reference="cancelled by agreement"))
    assert (await bob("/chips/wallet"))["last_rejection"]["amount"] == 50
    assert (await bob("/chips/wallet"))["points"] == 500
    await bob("/chips/request", dict(amount=1))


async def test_concurrent_withdraw_and_grant_are_mutually_exclusive(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/wallet.db")
    await create_all(engine)
    sm, hub = make_sessionmaker(engine), _Hub()
    async with sm.begin() as db:
        db.add(User(id=1, nickname="owner", name="yang"))
        db.add(User(id=2, nickname="bob", name="bob", points=200))
    await initialize_supply(sm)
    bob, owner = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    results = await asyncio.gather(
        bob("/chips/withdraw", dict(amount=100, client_id="w" * 16)),
        owner("/admin/grant", dict(uid=2, amount=1, reason="test", client_id="g" * 16)),
        return_exceptions=True,
    )
    assert sum(isinstance(x, dict) for x in results) == 1
    assert sum(isinstance(x, HTTPException) and x.status_code == 409 for x in results) == 1
    await engine.dispose()
