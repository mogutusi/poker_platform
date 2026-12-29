# POST /user/password 信封端点穷举(P7 改密码,见 docs/rest.md §用户资料 / changes/0064)。
# 内存 sqlite + 直接 await handler(同 test_profile);客户端侧用 derive_rest_keys 封拆信封。
# 覆盖:happy(改后旧哈希验新密码过、旧不过 + 响应 status:ok)、旧密码错 403 不改库、新密码空 400、
# 缺参/非字符串 400、未启用密码 403、未知/重放 sid 401(信封继承)、DB 错 500、会话 name 无行 500、路由注册。


import pytest
from fastapi import HTTPException
from sqlalchemy.pool import StaticPool

from tests.rest._sealed import open_resp, seal_req
from app.auth.passwords import hash_password, verify_password
from app.auth.session import SessionStore
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import User
from app.rest.profile import make_profile_router
from app.rest.secure import SecureRequest

_T0 = 1_000_000.0
_TTL = 3600
_ROUNDS = 500
_OLD = "old-correct-horse"


async def _setup():
    engine = make_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    await create_all(engine)
    sm = make_sessionmaker(engine)
    async with sm() as s:
        async with s.begin():
            s.add(User(id=1, nickname="Alice", points=100, name="alice",
                       hash_password=hash_password(_OLD, _ROUNDS)))  # 已启用密码
            s.add(User(id=2, nickname="NoPw", points=0, name="nopw"))  # name 有、hash NULL:未启用密码
    return sm


def _endpoint(router):
    routes = [r for r in router.routes if getattr(r, "path", None) == "/user/password"]
    assert len(routes) == 1, "/user/password 路由应恰好注册一条"
    return routes[0].endpoint


def _seal_req(sid, session, seq, params=None, **kwargs):
    return seal_req("/user/password", sid, session, seq, params or {}, **kwargs).frame


def _open_resp(sid, session, resp):
    return open_resp("/user/password", sid, session, resp)


async def _change(store, sm, sid: str, frame_hex: str, now: float = _T0):
    router = make_profile_router(lambda: sm, store, now=lambda: now)
    return await _endpoint(router)(SecureRequest(sid=sid, frame=frame_hex))


async def _current_hash(sm, uid: int) -> str | None:
    async with sm() as s:
        return (await s.get(User, uid)).hash_password


async def test_happy_path_changes_hash():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    before = await _current_hash(sm, 1)
    resp = await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-200"}))
    seq, data = _open_resp(sid, session, resp)
    assert seq == 1 and data == {"status": "ok"}  # 响应封回、seq 回显
    after = await _current_hash(sm, 1)
    assert after != before  # 哈希已换(新盐)
    assert verify_password("new-pw-200", after) and not verify_password(_OLD, after)  # 新密码生效、旧作废


async def test_change_password_does_not_clobber_other_columns():
    # 定向列 UPDATE(SET hash_password)不碰 points/nickname/name —— 兑现「与 PersistWriter 列不相交」(0064)。
    # 若退化成整行 merge,points/nickname 会被写 NULL / 默认值(此测杀该回归)。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-200"}))
    async with sm() as s:
        user = await s.get(User, 1)
        assert user.points == 100 and user.nickname == "Alice" and user.name == "alice"  # 其它列原封


async def test_wrong_old_password_403_no_change():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    before = await _current_hash(sm, 1)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": "WRONG", "new_password": "x-new-car7"}))
    assert ei.value.status_code == 403
    assert await _current_hash(sm, 1) == before  # 未改库


async def test_password_change_does_not_overwrite_concurrent_change(monkeypatch):
    from app.rest import profile

    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    frame = _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-234"})
    winner = hash_password("concurrent-change", _ROUNDS)
    write = profile.update_password_hash

    async def race(sm, uid, old, new):
        assert await write(sm, uid, old, winner)
        return await write(sm, uid, old, new)

    monkeypatch.setattr(profile, "update_password_hash", race)
    with pytest.raises(HTTPException) as exc:
        await _change(store, sm, sid, frame)
    assert exc.value.status_code == 403
    assert await _current_hash(sm, 1) == winner


async def test_password_not_enabled_403():
    # name 有、hash NULL(未启用密码)→ 无旧密码可验 → 403(不崩,verify 不接触 None)。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("nopw", "NoPw", _T0, uid=2)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": "whatever", "new_password": "new-pw-345"}))
    assert ei.value.status_code == 403


async def test_empty_new_password_400():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "   "}))
    assert ei.value.status_code == 400


@pytest.mark.parametrize("params", [
    {"old_password": _OLD},  # 缺 new_password
    {"new_password": "new-pw-345"},  # 缺 old_password
    {"old_password": 5, "new_password": "new-pw-345"},  # 非字符串
    {"old_password": _OLD, "new_password": ["x"]},  # 非字符串
])
async def test_malformed_params_400(params):
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, params))
    assert ei.value.status_code == 400


async def test_unknown_sid_401():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, "bogus", _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "x-new-car7"}))
    assert ei.value.status_code == 401


async def test_replayed_frame_401():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    frame = _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "x-new-car7"})
    await _change(store, sm, sid, frame)  # 首投成功(改成 x-new)
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, frame)  # 同 seq 重放 → 窗拒
    assert ei.value.status_code == 401


async def test_change_to_same_password_still_rehashes():
    # 同一个合规密码也使用新盐。
    sm = await _setup()
    strong = "nine-or-more-8"
    async with sm.begin() as db:
        (await db.get(User, 1)).hash_password = hash_password(strong, _ROUNDS)
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    before = await _current_hash(sm, 1)
    await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": strong, "new_password": strong}))
    after = await _current_hash(sm, 1)
    assert after != before and verify_password(strong, after)  # 哈希换了(新盐)、密码仍验得过


async def test_write_path_error_500_leaves_hash_unchanged():
    # 写路径失败(load 成功、update 抛)→ 500(区别于 load 失败的 500);且未改库(旧密码仍有效)。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    calls = {"n": 0}

    def _flaky():
        calls["n"] += 1
        if calls["n"] >= 2:  # 第 1 次(load)给真 sm,第 2 次(write)抛 → 命中写路径 try/except
            raise RuntimeError("write down")
        return sm

    router = make_profile_router(_flaky, store, now=lambda: _T0)
    with pytest.raises(HTTPException) as ei:
        await _endpoint(router)(
            SecureRequest(sid=sid, frame=_seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "x-new-car7"}))
        )
    assert ei.value.status_code == 500
    assert verify_password(_OLD, await _current_hash(sm, 1))  # 写失败 → 库未改,旧密码仍有效


async def test_db_lookup_error_500():
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)

    def _raising_sessionmaker():
        raise RuntimeError("db down")

    router = make_profile_router(_raising_sessionmaker, store, now=lambda: _T0)
    with pytest.raises(HTTPException) as ei:
        await _endpoint(router)(SecureRequest(sid=sid, frame=_seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-345"})))
    assert ei.value.status_code == 500


async def test_session_name_without_db_row_500():
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("ghost", "Ghost", _T0, uid=999)  # DB 无 ghost
    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-345"}))
    assert ei.value.status_code == 500


def test_create_app_registers_change_password_route():
    from app.shell.lifespan import create_app

    app = create_app()
    routes = [r for r in app.routes if getattr(r, "path", None) == "/user/password"]
    assert len(routes) == 1 and "POST" in routes[0].methods


async def test_password_change_revokes_other_sessions_but_keeps_current():
    # 0097:改密即吊销该账号其它设备的会话——改密要求旧密码作第二因子,能走到这里的必是本人;
    # 「怀疑号被盗 → 改密码」是用户唯一的自救手段,旧会话还活着这个手段就等于没有。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)  # 当前这台
    sid_phone, session_phone = store.create("alice", "Alice", _T0, uid=1)  # 另一台设备(或窃取者)
    sid_bob, session_bob = store.create("bob", "Bob", _T0, uid=2)  # 别的账号

    await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-200"}))

    assert store.lookup(sid, _T0) is session  # 当前会话留着:别把正在操作的人自己踢下线
    assert store.lookup(sid_phone, _T0) is None  # 其它设备被吊销
    assert session_phone.expires_at == 0.0  # 且对象判死 → 它那条活 ws 下一帧被 4401 关掉
    assert store.lookup(sid_bob, _T0) is session_bob and session_bob.expires_at > _T0  # 不误伤别的账号


async def test_failed_password_change_revokes_nothing():
    # 旧密码错 → 403 且不改库,也不能顺手把人家其它会话清了(否则成了「猜错密码即踢人下线」的骚扰面)。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    sid_phone, session_phone = store.create("alice", "Alice", _T0, uid=1)

    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": "wrong", "new_password": "new-pw-345"}))
    assert ei.value.status_code == 403
    assert store.lookup(sid_phone, _T0) is session_phone and session_phone.expires_at > _T0


async def test_db_write_failure_revokes_nothing(monkeypatch):
    # 吊销必须排在**成功写库之后**:写库失败还把人踢下线 = 密码没改、其它设备却全掉线,
    # 用户既没自救成、又被打断。变异(把吊销提到 await 之前)会让这条红。
    #
    # 注意这里要打的是 update_password_hash 而不是 sessionmaker:后者在更早的
    # load_password_for_change 就会先炸,根本走不到写库这一步,那样测的是查询失败、不是写失败。
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    sid_phone, session_phone = store.create("alice", "Alice", _T0, uid=1)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("write failed")

    monkeypatch.setattr("app.rest.profile.update_password_hash", _boom)

    with pytest.raises(HTTPException) as ei:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": "new-pw-345"}))
    assert ei.value.status_code == 500
    assert await _current_hash(sm, 1) is not None  # 密码没被改
    assert store.lookup(sid_phone, _T0) is session_phone and session_phone.expires_at > _T0  # 也没被误吊销


@pytest.mark.parametrize("weak", [
    "A7bcdefg", "a9" + "界" * 63, "abcdefghijk", "123456789", "１２３abcdefgh",
    "数字也不算123456789", "Password123!", "ADMIN123456", "qwerty123", "abc123456",
    "Alice2026!", "devpass123", "1q2w3e4r5t", "A12345678", "aa9fig\udfffghj",
])
async def test_weak_new_password_rejected_without_changing_legacy_credentials(weak):
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    before = await _current_hash(sm, 1)
    with pytest.raises(HTTPException) as err:
        await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": weak}))
    assert err.value.status_code == 400 and weak not in err.value.detail
    assert await _current_hash(sm, 1) == before


@pytest.mark.parametrize("new", ["Mn6pQwZ3X", "Aa9" + "界" * 61])
async def test_valid_boundary_new_password_still_accepts_old_legacy_password(new):
    sm = await _setup()
    store = SessionStore(_TTL)
    sid, session = store.create("alice", "Alice", _T0, uid=1)
    await _change(store, sm, sid, _seal_req(sid, session, 1, {"old_password": _OLD, "new_password": new}))
    assert verify_password(new, await _current_hash(sm, 1))
