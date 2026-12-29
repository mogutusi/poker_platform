"""发行、提现与历史流水全量核对。只用隔离 SQLite。"""
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app import gameconfig
from app.core.records import ChipGrantWrite, PointsWrite
from app.db.ledger import BalanceChange, Ledger, Settlement
from app.db.models import ChipGrant, ChipRequest, ChipSupply, TableBalance, User, WalletEntry
from app.db.orm_persister import OrmPersister
from app.db.reconciliation import initialize_supply, reconcile, verify_and_guard
from app.db.user_writes import issue_login
from tests.shell.test_admin_chips import T, _chips, _db, _Hub


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "live")
    monkeypatch.setattr(gameconfig.config, "TRIAL_INITIAL_POINTS", 20_000)
    monkeypatch.setattr(gameconfig.config, "CHIP_ADMIN_NAME", "yang")


async def _issue(sm, *, reset=False, points=0, name="dave"):
    return await issue_login(sm, name, name, "fixture", "00" * 16, T.timestamp(), 3600, points, reset)


def _batch(rid, amount=100):
    grant = ChipGrantWrite(admin_uid=1, target_uid=2, amount=amount, room="", applied="account",
                           grant_key=f"req:{rid}", created_at=T)
    return Settlement("receipt", "GrantChips", "", T, (BalanceChange(2, 0, 0, amount),),
                      grant=grant, request_id=rid)


async def test_trial_funds_each_new_account_only_once(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    sm = await _db()
    assert (await _issue(sm, reset=True))[0] is None
    for i in range(9):
        assert await _issue(sm, name=f"player{i}") == (1, None)
    assert (await _issue(sm, name="player0", points=20_000, reset=True))[0] is None
    assert await _issue(sm, name="player0", reset=True) == (2, None)
    report = await reconcile(sm)
    assert report.ok and report.issued == report.actual == 9 * 20_000
    async with sm() as db:
        credits = (await db.scalars(select(WalletEntry))).all()
        assert len(credits) == 9
        assert all(row.kind == "initial_credit" and row.points == 20_000 for row in credits)


async def test_trial_disallows_new_withdrawal_without_freezing_account(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    sm, hub = await _db(), _Hub()
    bob, admin = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    pending = (await bob("/chips/request", dict(amount=100)))["id"]
    await admin("/admin/resolve", dict(id=pending, approve=True))
    assert await Ledger(sm).commit(_batch(pending))
    with pytest.raises(HTTPException) as err:
        await bob("/chips/withdraw", dict(amount=50, client_id="w" * 16))
    assert err.value.status_code == 403
    mine = await bob("/chips/mine")
    assert mine["operation_mode"] == "trial" and mine["withdrawal"] is None
    assert mine["points"] == 100 and mine["grant_capacity"] == mine["holding_limit"] - 100
    report = await reconcile(sm)
    assert report.ok and (report.issued, report.withdrawn, report.actual) == (100, 0, 100)


async def test_trial_rejects_legacy_grant_to_seat_and_untracked_credits(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    sm = await _db()
    async with sm.begin() as db:
        row = ChipRequest(uid=2, amount=100, status="issuing", resolved_by=1, created_at=T, resolved_at=T)
        db.add(row)
    batch = _batch(row.id)
    batch = replace(batch, grant=replace(batch.grant, applied="seat", room="r"))
    assert await Ledger(sm).commit(batch) is None
    assert await Ledger(sm).commit(batch) is False
    with pytest.raises(ValueError, match="manual review"):
        await OrmPersister(sm).flush({}, [replace(batch.grant, credit=True)])
    with pytest.raises(ValueError, match="manual review"):
        await OrmPersister(sm).flush({("user", "2"): PointsWrite(uid=2, points=900)}, [])
    async with sm() as db:
        assert (await db.get(ChipRequest, row.id)).status == "blocked"
        assert (await db.get(User, 2)).points == 0
        assert await db.scalar(select(ChipGrant)) is None
    assert (await reconcile(sm)).issued == 0


@pytest.mark.parametrize("direct", [True, False])
async def test_live_issued_and_withdrawn_once_without_double_counting_tables(direct):
    sm, hub = await _db(), _Hub()
    bob, admin = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    assert (await _issue(sm, points=5))[0] is None
    assert await _issue(sm) == (1, None)
    if direct:
        rid = (await admin("/admin/grant", dict(uid=2, amount=100, reason="test", client_id="g" * 16)))["id"]
    else:
        rid = (await bob("/chips/request", dict(amount=100)))["id"]
        await admin("/admin/resolve", dict(id=rid, approve=True))
    assert (await reconcile(sm)).issued == 0
    ledger, batch = Ledger(sm), _batch(rid)
    assert await ledger.commit(batch)
    assert await ledger.commit(batch)
    assert not await ledger.commit(replace(batch, operation_id="other"))
    assert await ledger.commit(Settlement("buy", "BuyIn", "r", T, (BalanceChange(2, 0, 30, -30, 100),)))
    report = await reconcile(sm)
    assert report.ok and (report.issued, report.accounts, report.tables) == (100, 70, 30)
    assert await ledger.refund_tables() == 1
    wid = (await bob("/chips/withdraw", dict(amount=50, client_id="w" * 16)))["id"]
    assert (await reconcile(sm)).withdrawn == 0
    decision = dict(id=wid, paid=True, reference="proof")
    await admin("/admin/withdrawal", decision)
    with pytest.raises(HTTPException):
        await admin("/admin/withdrawal", decision)
    await bob("/chips/confirm", dict(id=wid))
    report = await reconcile(sm)
    assert report.ok and (report.issued, report.withdrawn, report.actual) == (100, 50, 50)


async def test_guard_is_persistent_and_requires_verified_manual_release(monkeypatch):
    sm, hub = await _db(), _Hub()
    bob, admin = _chips(sm, hub, "bob"), _chips(sm, hub, "yang")
    rid = (await bob("/chips/request", dict(amount=100)))["id"]
    async with sm.begin() as db:
        (await db.get(User, 2)).points = 20
    report = await reconcile(sm)
    assert not report.ok and report.difference == 20 and not report.frozen
    assert (await verify_and_guard(sm)).frozen
    assert not (await verify_and_guard(sm, release=True)).ok
    assert (await bob("/chips/wallet"))["points"] == 20
    for endpoint, path, params in (
        (bob, "/chips/request", dict(amount=1)),
        (bob, "/chips/withdraw", dict(amount=1, client_id="a" * 16)),
        (admin, "/admin/resolve", dict(id=rid, approve=True)),
        (admin, "/admin/grant", dict(uid=3, amount=1, client_id="b" * 16, reason="test")),
    ):
        with pytest.raises(HTTPException) as exc:
            await endpoint(path, params)
        assert exc.value.status_code == 503
    await bob("/chips/cancel")
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    assert await _issue(sm) == (None, "funds paused")
    async with sm.begin() as db:
        (await db.get(User, 2)).points = 0
    assert not (await verify_and_guard(sm)).ok
    assert (await verify_and_guard(sm, release=True)).ok
    async with sm() as db:
        assert (await db.get(ChipSupply, 1)).reviewed_at is not None


async def test_production_funding_checks_between_periodic_audits(monkeypatch):
    sm, hub = await _db(), _Hub()
    admin = _chips(sm, hub, "yang")
    async with sm.begin() as db:
        (await db.get(User, 3)).points = 10
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "production")
    with pytest.raises(HTTPException) as exc:
        await admin("/admin/grant", dict(uid=2, amount=1, client_id="q" * 16, reason="test"))
    assert exc.value.status_code == 503 and not hub.submitted
    async with sm.begin() as db:
        await db.execute(delete(ChipSupply))
    await initialize_supply(sm)
    report = await verify_and_guard(sm, release=True)
    assert report.frozen and report.issue == "supply_missing"


async def test_cli_only_releases_after_manual_review_and_clean_audit(monkeypatch, tmp_path):
    from app.config import settings
    from app.db.engine import create_all, make_engine, make_sessionmaker
    from scripts.reconcile import check

    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/audit.db")
    engine = make_engine()
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        await initialize_supply(sm)
        async with sm.begin() as db:
            db.add(User(id=1, nickname="sample", points=10))
        assert await check(release=False) == 1
        assert await check(release=True) == 1
        async with sm.begin() as db:
            (await db.get(User, 1)).points = 0
        assert await check(release=False) == 1
        assert await check(release=True) == 0
        assert (await reconcile(sm)).ok
    finally:
        await engine.dispose()


async def test_equal_and_opposite_wallet_corruption_is_detected(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    sm = await _db()
    for name in ("new1", "new2"):
        assert await _issue(sm, name=name) == (1, None)
    async with sm.begin() as db:
        first, second = (await db.scalars(select(User).where(User.name.in_(("new1", "new2"))))).all()
        first.points -= 10
        second.points += 10
    report = await verify_and_guard(sm)
    assert report.difference == 0 and report.frozen and report.issue == "wallet_balance_mismatch"


@pytest.mark.parametrize("broken", [False, True])
async def test_legacy_first_balance_and_existing_history_are_checked(broken):
    sm = await _db()
    async with sm.begin() as db:
        await db.execute(delete(ChipSupply))
        (await db.get(User, 1)).points = 40
        (await db.get(User, 2)).points = 90
        db.add(TableBalance(uid=1, room="r", points=10))
        db.add(WalletEntry(uid=2, kind="grant", reference="test", points_before=20, points=100,
                           table_before=0, table_points=0, created_at=T))
        db.add(WalletEntry(uid=2, kind="withdrawal", reference="test2", points_before=101 if broken else 100,
                           points=90, table_before=0, table_points=0, created_at=T))
    await initialize_supply(sm)
    report = await reconcile(sm)
    assert report.legacy and report.opening == 70 and report.issued == 80
    assert report.ok is (not broken)
    assert report.frozen is broken
    if broken:
        assert report.frozen_reason == "wallet_history_mismatch"
    async with sm.begin() as db:
        (await db.get(User, 1)).points += 1
    await initialize_supply(sm)
    assert (await reconcile(sm)).opening == 70
