"""所有测试只使用临时 SQLite 和虚拟应用。"""
import time

import pytest
from sqlalchemy import inspect, text

from app import gameconfig
from app.auth.session import SessionStore
from app.db.accounts import set_disabled, sync_accounts
from app.db.capacity import GIB, sample, trend
from app.db.deployment import schema_head
from app.db.engine import check_database, create_all, make_engine, make_sessionmaker
from app.db.models import CapacitySample, User
from app.db.queries import load_identity_by_name, load_user_for_login
from app.rest.body_limit import BodyLimit


async def test_production_never_bootstraps_or_accepts_old_missing_or_drifted_schema(monkeypatch):
    engine = make_engine("sqlite+aiosqlite://")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(gameconfig.config, "APP_ENV", "production")
            with pytest.raises(RuntimeError, match="Unversioned"):
                await create_all(engine)
            async with engine.begin() as db:
                assert not await db.run_sync(lambda conn: inspect(conn).get_table_names())
        await create_all(engine)
        async with engine.begin() as db:
            await db.execute(text("CREATE TABLE alembic_version(version_num VARCHAR(32))"))
            await db.execute(text("INSERT INTO alembic_version VALUES ('f0b384b84588')"))
        monkeypatch.setattr(gameconfig.config, "APP_ENV", "production")
        with pytest.raises(RuntimeError, match="revision mismatch"):
            await create_all(engine)
        async with engine.begin() as db:
            await db.execute(text("UPDATE alembic_version SET version_num = :head"), {"head": schema_head()})
        await check_database(engine)
        async with engine.begin() as db:
            await db.execute(text("DROP TABLE mediablob"))
        with pytest.raises(RuntimeError, match="mediablob"):
            await create_all(engine)
    finally:
        await engine.dispose()


async def test_binding_prevents_changing_trial_budget_or_opening_as_live(monkeypatch):
    engine = make_engine("sqlite+aiosqlite://")
    monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "trial")
    try:
        await create_all(engine)
        await check_database(engine)
        monkeypatch.setattr(gameconfig.config, "TRIAL_INITIAL_POINTS", 12345)
        with pytest.raises(RuntimeError, match="opening points"):
            await check_database(engine)
        monkeypatch.setattr(gameconfig.config, "OPERATION_MODE", "live")
        with pytest.raises(RuntimeError, match="OPERATION_MODE"):
            await create_all(engine)
    finally:
        await engine.dispose()


async def test_local_account_state_prevents_login_and_revokes_existing_connections():
    engine = make_engine("sqlite+aiosqlite://")
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        async with sm.begin() as db:
            db.add_all([User(id=1, name="one", nickname="A"), User(id=2, name="two", nickname="B")])
        store = SessionStore(3600)
        now = time.time()
        _, old = store.create("one", "A", now - 10, uid=1)
        _, other = store.create("two", "B", now, uid=2)
        assert await set_disabled(sm, "one", True)
        assert not await set_disabled(sm, "one", True)
        assert await load_user_for_login(sm, "one") is None
        assert await load_identity_by_name(sm, "one") is None
        await sync_accounts(sm, store)
        assert old.revoked.is_set() and not other.revoked.is_set()
        _, stale = store.create("one", "A", now - 10, uid=1)
        assert await set_disabled(sm, "one", False)
        assert await load_user_for_login(sm, "one")
        _, new = store.create("one", "A", time.time() + 1, uid=1)
        await sync_accounts(sm, store)
        assert stale.revoked.is_set() and not new.revoked.is_set()
    finally:
        await engine.dispose()


async def test_capacity_samples_are_bounded_and_low_space_warns(tmp_path):
    engine = make_engine("sqlite+aiosqlite://")
    try:
        await create_all(engine)
        sm = make_sessionmaker(engine)
        def row(day, free):
            return CapacitySample(day=day, db_bytes=GIB, free_bytes=free * GIB, total_bytes=100 * GIB,
                                  latest_hand_id=10)
        async with sm.begin() as db:
            db.add(row(1, 50))
        await sample(sm, tmp_path)
        await sample(sm, tmp_path)
        async with sm() as db:
            assert await db.scalar(text("SELECT count(*) FROM capacitysample")) == 1
        assert not trend(row(10, 60), None)["warning"]
        assert trend(row(10, 19), None)["warning"]
        projected = trend(row(10, 30), row(3, 37))
        assert projected["warning"] and projected["estimated_days_to_reserve"] == 10
    finally:
        await engine.dispose()


@pytest.mark.parametrize("headers,expected", [
    ([], 413), ([(b"content-length", b"50")], 413), ([(b"content-encoding", b"gzip")], 415), ([], 200),
])
async def test_post_body_bounded_before_json_and_across_chunks(headers, expected):
    statuses = []
    parts = [b"ab", b"cd" if expected == 200 else b"cde"]
    async def receive():
        part = parts.pop(0)
        return dict(type="http.request", body=part, more_body=bool(parts))
    async def send(message):
        if "status" in message:
            statuses.append(message["status"])
    async def app(scope, receive, send):
        assert (await receive())["body"] == b"abcd"
        await send({"status": 200})
    await BodyLimit(app, 4)(dict(type="http", method="POST", headers=headers), receive, send)
    assert statuses == [expected]
