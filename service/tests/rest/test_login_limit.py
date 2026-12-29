"""从登录端点验证全局、同账号准入与真实密码失败计数，使用可控时钟和本地账号替身。"""

import asyncio
import secrets
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import gameconfig
from app.auth.passwords import hash_password
from app.auth.session import SessionStore
from app.db.queries import LoginUser
from app.rest import login
from tests.rest.test_login import _KUSER, _PW, _ROUNDS, _T0, _TTL, _endpoint, _frame, _response


@pytest.fixture
def service(monkeypatch):
    state = SimpleNamespace(seconds=0.0, lookups=[], store=SessionStore(_TTL), users={})
    hashed = hash_password(_PW, _ROUNDS)
    for uid, name in enumerate(("alice", "bob", "carol"), start=1):
        state.users[name] = LoginUser(uid, name, name, hashed, _KUSER.hex(), None, None)

    async def load(_db, name):
        state.lookups.append(name)
        return state.users.get(name)

    monkeypatch.setattr(login, "load_user_for_login", load)
    state.login = _endpoint(login.make_login_router(
        lambda: None, state.store, now=lambda: _T0 + state.seconds, clock=lambda: state.seconds,
    ))
    return state


def request(nonce, name="alice", password=_PW, key=_KUSER, **extra):
    payload = dict(client_nonce=str(nonce), password=password, **extra)
    return login.LoginRequest(name=name, frame=_frame(payload, key=key, name=name))


async def denied(service, req, retry=None):
    with pytest.raises(HTTPException) as failure:
        await service.login(req)
    if retry is None:
        assert failure.value.status_code == 401 and failure.value.detail == "login failed"
    else:
        assert failure.value.status_code == 429
        assert failure.value.headers == {"Retry-After": str(retry)}


async def test_fifth_bad_password_starts_cooldown_success_and_timeout_reset(service):
    for index in range(4):
        await denied(service, request(index, password="wrong"))
    await service.login(request("ok"))
    failed = [request(index + 5, password="wrong") for index in range(5)]
    for frame in failed:
        await denied(service, frame)
    before = len(service.lookups)
    await denied(service, request("blocked"), 30)
    service.seconds += 0.75
    await denied(service, request("blocked"), 30)
    service.seconds += 29
    await denied(service, request("blocked"), 1)
    assert len(service.lookups) == before  # 处于冷却期不读库
    await service.login(request("ok", name="bob"))
    service.seconds = 30
    for frame in failed:
        await denied(service, frame)  # 过去的失败包不能再冷却一次
    for index in range(4):
        await denied(service, request(index + 20, ts=_T0 + 30, password="wrong"))
    await service.login(request("recovered", ts=_T0 + 30))
    assert len(service.store) == 3


async def test_only_fresh_verified_distinct_failures_count(service, monkeypatch):
    checks = []
    original = login.verify_password

    def checked(*args):
        checks.append(True)
        return original(*args)

    monkeypatch.setattr(login, "verify_password", checked)
    good = request("ok")
    await service.login(good)
    wrong = request("bad", password="wrong")
    await denied(service, wrong)
    window = gameconfig.LOGIN_REPLAY_WINDOW_SECONDS
    for req in (
        good, wrong, request("bad-key", key=secrets.token_bytes(16)),
        request("ok", password="wrong"),  # 已成功的 nonce
        request("stale", ts=_T0 - window - 1, password="wrong"),
        request("future", ts=_T0 + window + 1, password="wrong"),
        request("bad-context", role="server", password="wrong"),
        request("bad-password", password=123), request("empty-password", password=""),
        request("surrogate", password=chr(0xD800)), request("unknown", name="unknown"),
    ):
        await denied(service, req)
    assert len(checks) == 2  # 过时、重放、错钥、格式错误都不进入密码迭代
    for i in range(3):
        await denied(service, request("bad", password=f"other-{i}"))
    await service.login(request("bad"))  # 错误包不能占用正确密码的 nonce
    assert len(service.store) == 2


async def test_reusing_nonce_for_different_passwords_does_not_bypass_limit(service):
    for i in range(5):
        await denied(service, request("same", password=f"wrong-{i}"))
    await denied(service, request("correct"), 30)


async def test_key_rotation_shares_counter_and_expired_key_never_counts(service):
    new_key = secrets.token_bytes(16)
    service.users["alice"] = service.users["alice"]._replace(
        k_cur=new_key.hex(), k_prev=_KUSER.hex(), k_prev_until=_T0 + 1,
    )
    for i in range(3):
        await denied(service, request(i, password="wrong"))
    service.seconds = 2
    for i in range(3, 8):
        await denied(service, request(i, password="wrong"))
    for i in range(8, 10):
        await denied(service, request(i, password="wrong", key=new_key))
    await denied(service, request("blocked", key=new_key), 30)
    service.seconds = 32
    req = request("new", key=new_key, ts=_T0 + 32)
    assert _response(new_key, req.frame, await service.login(req))["rotate"] is False


async def test_invalid_outer_input_never_occupies_a_database_slot(service):
    for name in ("", "a" * 16, "x" + chr(0), chr(0xD800)):
        await denied(service, login.LoginRequest(name=name, frame=request("ok").frame))
    for frame in ("", "G0" * 64, "34" * 63, "12" * (login.LOGIN_MAX_BYTES + 1)):
        await denied(service, login.LoginRequest(name="alice", frame=frame))
    assert service.lookups == []


async def test_admission_bounds_database_work_and_releases_cancelled_waiters(service, monkeypatch):
    blocked = asyncio.Event()
    entered = asyncio.Queue()

    async def load(_db, name):
        entered.put_nowait(name)
        await blocked.wait()
        return None

    monkeypatch.setattr(login, "load_user_for_login", load)
    tasks = []

    def submit(name):
        task = asyncio.create_task(denied(service, request("n", name=name)))
        tasks.append(task)
        return task

    try:
        first = submit("user0")
        submit("user1")
        assert await asyncio.wait_for(entered.get(), 1) == "user0"
        assert await asyncio.wait_for(entered.get(), 1) == "user1"
        await denied(service, request("same", name="user0"), 1)
        waiting = [submit(f"user{i}") for i in range(2, 10)]
        await asyncio.sleep(0)
        await denied(service, request("eleven", name="user10"), 1)
        assert entered.empty()
        waiting[-1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting[-1]
        replacement = submit("user9")
        await asyncio.sleep(0)
        assert not replacement.done()
        await denied(service, request("eleven", name="user10"), 1)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert await asyncio.wait_for(entered.get(), 1) == "user2"
        blocked.set()
        await asyncio.wait_for(asyncio.gather(*(t for t in tasks if not t.cancelled())), 2)
        await denied(service, request("retry", name="user0"))
    finally:
        blocked.set()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_same_name_cannot_start_another_password_check(service, monkeypatch):
    both_started = threading.Event()
    release = threading.Event()
    calls = []
    original = login.verify_password

    def held(*args):
        calls.append(True)
        if len(calls) == 2:
            both_started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(login, "verify_password", held)
    tasks = [asyncio.create_task(service.login(request("a", name=n))) for n in ("alice", "bob", "carol")]
    try:
        assert await asyncio.to_thread(both_started.wait, 3)
        await denied(service, request("busy", name="alice"), 1)
        await denied(service, request("queued", name="carol"), 1)
        assert service.lookups == ["alice", "bob"] and len(calls) == 2
        release.set()
        await asyncio.gather(*tasks)
        assert len(calls) == 3 and len(service.store) == 3
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_credential_changes_and_transient_errors_do_not_count_or_leak_slots(service, monkeypatch):
    original = login.load_user_for_login
    account = service.users["alice"]
    changed = account._replace(nickname="changed")
    rows = iter([account, changed] * 6)

    async def load(*args):
        return next(rows)

    monkeypatch.setattr(login, "load_user_for_login", load)
    for i in range(6):
        await denied(service, request(i, password="wrong"))
    await denied(service, request("db-error"))  # 读取异常，随后仍可登录
    monkeypatch.setattr(login, "load_user_for_login", original)
    await service.login(request("retry"))
    assert len(service.store) == 1


async def test_cancel_during_password_worker_keeps_its_slot_until_thread_finishes(service, monkeypatch):
    started, release = threading.Event(), threading.Event()
    original = login.verify_password

    def held(*args):
        started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(login, "verify_password", held)
    task = asyncio.create_task(service.login(request("cancel")))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()  # 取消 HTTP 协程无法终止已经启动的工作线程
        await denied(service, request("same"), 1)
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled() and len(service.store) == 0
    await service.login(request("retry"))
    assert len(service.store) == 1


async def test_damaged_stored_credentials_do_not_trigger_cooldown(service):
    original = service.users["alice"]
    service.users["alice"] = original._replace(hash_password="not-a-password-record")
    for i in range(6):
        await denied(service, request(i))
    service.users["alice"] = original
    await service.login(request("retry"))
    assert len(service.store) == 1


async def test_full_replay_cache_stops_new_password_work_before_check(service, monkeypatch):
    from app.auth.nonce import NonceCache

    monkeypatch.setattr(login, "NonceCache", lambda: NonceCache(capacity=1))
    service.login = _endpoint(login.make_login_router(
        lambda: None, service.store, now=lambda: _T0 + service.seconds, clock=lambda: service.seconds,
    ))
    await denied(service, request("old", password="wrong"))
    with monkeypatch.context() as patch:
        patch.setattr(login, "verify_password", lambda *_: pytest.fail("容量不足时不应再做密码计算"))
        await denied(service, request("new"), 1)
    service.seconds += 2 * gameconfig.LOGIN_REPLAY_WINDOW_SECONDS + 1
    await service.login(request("new", ts=_T0 + service.seconds))
    assert len(service.store) == 1
