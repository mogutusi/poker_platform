"""0115 管理员加筹码:shell 身份防护、账本落库(幂等)、/admin/grants 只给管理员看。"""

import json
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.pool import StaticPool

from app import gameconfig
from app.auth.channel import derive_rest_keys, open_envelope, seal_envelope
from app.auth.session import SessionStore
from app.core.commands import RequestChips, ResolveChipRequest
from app.core.records import ChipGrantWrite
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import ChipGrant, User
from app.db.orm_persister import OrmPersister
from app.rest.admin import make_admin_router
from app.rest.secure import SecureRequest
from app.shell.receiver import ADMIN_MAX_GRANT, _guard_admin, _guard_chip_request
from app.wire import client as wire_client
from tests.shell._fakes import drain, make_conn

T = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _admin_is_yang(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "ADMIN_NICKNAMES", "yang")


# ── 收端防护 ──
def test_admin_can_resolve():
    conn = make_conn("yang")
    cmd = _guard_admin(conn, wire_client.ResolveChipRequest(request_id=3, approve=True))
    assert isinstance(cmd, ResolveChipRequest) and (cmd.origin, cmd.request_id, cmd.approve) == ("yang", 3, True)
    assert drain(conn) == []


def test_non_admin_cannot_approve():
    conn = make_conn("bob")
    assert _guard_admin(conn, wire_client.ResolveChipRequest(request_id=3, approve=True)) is None
    assert [e.code.value for e in drain(conn)] == ["NOT_ADMIN"]


def test_anyone_can_request_within_bounds():
    conn = make_conn("bob")
    cmd = _guard_chip_request(conn, wire_client.RequestChips(amount=200))
    assert isinstance(cmd, RequestChips) and (cmd.origin, cmd.amount) == ("bob", 200)


@pytest.mark.parametrize("amount", [0, -5, ADMIN_MAX_GRANT + 1])
def test_bad_request_amount_refused(amount):
    conn = make_conn("bob")
    assert _guard_chip_request(conn, wire_client.RequestChips(amount=amount)) is None
    assert [e.code.value for e in drain(conn)] == ["INVALID_AMOUNT"]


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
    return sm


def _grant(key, target=2, amount=200, applied="seat", at=T):
    return ChipGrantWrite(admin_uid=1, target_uid=target, amount=amount, room="r1", applied=applied, grant_key=key, created_at=at)


async def test_grant_is_logged_once_even_if_replayed():
    sm = await _db()
    p = OrmPersister(sm)
    await p.flush({}, [_grant("g1")])
    await p.flush({}, [_grant("g1")])  # 重放(drain / 崩溃后)不重复记账
    async with sm() as s:
        assert await s.scalar(select(func.count()).select_from(ChipGrant)) == 1
        row = (await s.execute(select(ChipGrant))).scalar_one()
        assert (row.admin_uid, row.target_uid, row.amount, row.applied) == (1, 2, 200, "seat")


async def test_unstamped_grant_is_a_bug():
    sm = await _db()
    with pytest.raises(Exception):
        await OrmPersister(sm).flush({}, [_grant("")])


# ── /admin/grants ──
def _call(sm, store, sid, session, params=None, seq=1):
    router = make_admin_router(lambda: sm, store, now=lambda: 1_000_000.0)
    ep = next(r.endpoint for r in router.routes if getattr(r, "path", None) == "/admin/grants")
    enc, mac = derive_rest_keys(session.token)
    frame = seal_envelope(enc, mac, seq, json.dumps(params or {}).encode()).hex()
    return ep(SecureRequest(sid=sid, frame=frame))


async def test_ledger_lists_newest_first_with_totals():
    sm = await _db()
    await OrmPersister(sm).flush(
        {}, [_grant("a", amount=200), _grant("b", target=3, amount=500, applied="after_hand"), _grant("c", amount=100)]
    )
    store = SessionStore(3600)
    sid, session = store.create("yang", "yang", 1_000_000.0)
    resp = await _call(sm, store, sid, session)
    enc, mac = derive_rest_keys(session.token)
    _, raw = open_envelope(enc, mac, bytes.fromhex(resp.frame), 1 << 20)
    data = json.loads(raw)
    assert [(g["nickname"], g["amount"]) for g in data["grants"]] == [("bob", 100), ("carol", 500), ("bob", 200)]
    assert data["grants"][0]["admin"] == "yang"
    assert {t["nickname"]: (t["total"], t["count"]) for t in data["totals"]} == {"carol": (500, 1), "bob": (300, 2)}


async def test_ledger_is_admin_only():
    sm = await _db()
    store = SessionStore(3600)
    sid, session = store.create("bob", "bob", 1_000_000.0)
    with pytest.raises(HTTPException) as e:
        await _call(sm, store, sid, session)
    assert e.value.status_code == 403


# ── 只开一张桌(0116)──
async def test_only_room_refuses_other_tables(monkeypatch):
    from app.shell.receiver import _frame_to_command

    monkeypatch.setattr(gameconfig.config, "ONLY_ROOM", "dev")
    conn = make_conn("bob")
    # 被拒发生在读 DB 之前,其余依赖用不到
    out = await _frame_to_command(conn, '{"type":"join_room","room":"ghost"}', None, None, None, None, None, None)  # type: ignore[arg-type]
    assert out is None
    assert [e.code.value for e in drain(conn)] == ["TABLE_CLOSED"]
