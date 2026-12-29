"""滑动会话仅信任受保护的续期请求，绝对上限在首次签发时固定。"""
import pytest
from fastapi import HTTPException

from app import gameconfig
from app.auth.session import SessionStore
from app.rest.profile import make_profile_router
from app.rest.secure import open_request
from tests.rest._sealed import T0, open_resp, seal_req


def endpoint(store, now):
    router = make_profile_router(lambda: None, store, now=now)
    return next(route.endpoint for route in router.routes if route.path == "/user/renew")


async def test_valid_activity_can_renew_to_absolute_deadline_only(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "SESSION_ABSOLUTE_TTL_SECONDS", 57600)
    monkeypatch.setattr(gameconfig.config, "SESSION_ACTIVITY_INTERVAL_SECONDS", 60)
    store = SessionStore(3600)
    sid, session = store.create("a", "alice", T0, uid=1, confirmed=False)
    clock = T0 + 1
    renew = endpoint(store, lambda: clock)
    request = seal_req("/user/renew", sid, session, 1, {})
    response = await renew(request)
    seq, data = open_resp("/user/renew", sid, session, response)
    assert seq == 1 and session.confirmed
    assert data == {"exp": clock + 3600, "absolute_exp": T0 + 57600, "idle_seconds": 3600,
                    "activity_interval_seconds": 60}
    window = session.rest_window
    token = session.token
    for i in range(1, 32):
        clock = T0 + i * 1800
        await renew(seal_req("/user/renew", sid, session, i + 1, {}))
        assert session.expires_at == min(clock + 3600, T0 + 57600)
        assert store.lookup(sid, clock) is session
        assert session.token == token and session.rest_window is window and session.issued_at == T0
    clock = T0 + 57600
    with pytest.raises(HTTPException) as err:
        await renew(seal_req("/user/renew", sid, session, 33, {}))
    assert err.value.status_code == 401
    assert store.lookup(sid, clock) is None and session.revoked.is_set()


async def test_replay_automatic_polling_or_parameters_cannot_renew():
    store = SessionStore(3600)
    sid, session = store.create("a", "alice", T0, uid=1)
    clock = T0 + 1200
    renew = endpoint(store, lambda: clock)
    first = seal_req("/user/renew", sid, session, 1, {})
    await renew(first)
    expiry = clock + 3600
    clock = expiry - 1
    poll = seal_req("/lobby/rooms", sid, session, 2, {})
    with pytest.raises(HTTPException) as error:
        await renew(poll)
    assert error.value.status_code == 401
    open_request(store, poll, clock, "/lobby/rooms")
    with pytest.raises(HTTPException) as error:
        await renew(first)
    assert error.value.status_code == 401
    with pytest.raises(HTTPException) as error:
        await renew(seal_req("/user/renew", sid, session, 3, {"exp": T0 + 99999}))
    assert error.value.status_code == 400
    assert session.expires_at == expiry
    clock = expiry
    with pytest.raises(HTTPException) as error:
        await renew(seal_req("/user/renew", sid, session, 4, {}))
    assert error.value.status_code == 401


def test_revocation_uses_original_issue_time_even_after_renewal():
    store = SessionStore(3600)
    _, old = store.create("a", "alice", T0, uid=1)
    _, recent = store.create("a", "alice", T0 + 90, uid=1)
    assert old.renew(T0 + 100)
    assert store.revoke_all_for_name("a", issued_before=T0 + 60) == 1
    assert old.revoked.is_set() and not old.renew(T0 + 101)
    assert recent.renew(T0 + 101)


def test_unconfirmed_or_expired_session_cannot_self_extend(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "SESSION_CONFIRM_SECONDS", 20)
    store = SessionStore(3600)
    sid, session = store.create("a", "alice", T0, uid=1, confirmed=False)
    assert session.confirm_by == T0 + 20 and not session.renew(T0 + 1)
    assert store.lookup(sid, T0 + 20) is None
    assert session.revoked.is_set()
    _, active = store.create("a", "alice", T0, uid=1)
    assert not active.renew(active.expires_at)
