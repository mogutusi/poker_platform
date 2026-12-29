"""P5 ws 安全信道接线(changes/0061):Receiver/Sender 逐帧加解密 + `/ws?sid=` 握手 + 逐会话 seq。
验加密路端到端(Sender seal→客户端 open / 客户端 seal→Receiver open→穿 GameLoop)、FrameError 关连接、
会话信道缓存(seq 逐会话连续 → 跨重连挡重放)、`/ws` 路由注册。明文 dev 路不受影响(既有 test_receiver 覆盖)。"""

import asyncio
import secrets
import time
from unittest.mock import AsyncMock

import pytest
from starlette.datastructures import Headers

from sqlalchemy.pool import StaticPool

from app import gameconfig
from app.auth.channel import SecureChannel
from app.auth.session import SessionStore
from app.core.commands import Connect, Disconnect
from app.core.domain import UserState
from app.core.enums import UserStatus
from app.db.engine import make_engine, make_sessionmaker
from app.shell.connection import Connection
from app.shell.lifespan import _channel_for, create_app
from app.shell.receiver import run_receiver
from app.shell.sender import sender_loop
from app.wire.server import StateSnapshot, UserStatusChanged
from tests.builders import make_world, room_with
from tests.shell._fakes import FakeWS, Shell
from tests.shell._ws_auth import ProvingWS, make_proof

_MAX = gameconfig.WS_FRAME_MAX_BYTES


def _world():
    return make_world(
        rooms={"r1": room_with(users_in_room={"alice": UserStatus.WATCHING})},
        users={"alice": UserState(uid=1, nickname="alice", points=500, room="r1")},
    )


def _sm():
    # 未配置的 sessionmaker:非 JoinRoom 帧不读 DB(catch-up best-effort 吞 DB 错),够用。
    return make_sessionmaker(
        make_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    )


def _client_channel(token: bytes) -> SecureChannel:
    # 客户端侧信道(同会话 token → 与服务端密钥一致;各自计双向 seq,同 crypto/test_channel._pair)。
    return SecureChannel.derive(token, _MAX)


def _open_ordered(client_ch: SecureChannel, frames: list[bytes]) -> list[str]:
    # 按发出顺序逐帧 open(client 入站 seq 单调,须顺序解);返回明文 JSON 串列表。
    return [client_ch.open(f).decode("utf-8") for f in frames]


async def _settle(cond, timeout: float = 1.0) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if cond():
            return True
        await asyncio.sleep(0.005)
    return cond()


async def _shutdown(*tasks):
    for t in tasks:
        t.cancel()
    for t in tasks:
        try:
            await t
        except asyncio.CancelledError:
            pass


# ── Sender:出站 seal + 保序 ──


async def test_sender_seals_outbound_and_client_opens_in_order():
    token = secrets.token_bytes(32)
    server_ch = SecureChannel.derive(token, _MAX)
    client_ch = _client_channel(token)
    conn = Connection.create(nick="alice", session_id="s1", ws=FakeWS(), channel=server_ch)
    for i in range(10):
        conn.outbound.put_nowait(UserStatusChanged(nickname="alice", status=UserStatus.SITTING_IN, seat_position=i, new_here=True))
    task = asyncio.create_task(sender_loop(conn))
    try:
        await _settle(lambda: len(conn.ws.sent_bytes) >= 10)
        assert conn.ws.sent == []  # 加密路不走 send_text
        # 客户端按序解密还原 → 座位号 0..9 严格保序(seal 逐帧 seq 递增,client open 校验单调)
        seats = [UserStatusChanged.model_validate_json(j).seat_position for j in _open_ordered(client_ch, conn.ws.sent_bytes)]
        assert seats == list(range(10))
    finally:
        await _shutdown(task)


# ── Receiver:入站 open → 穿 GameLoop → 出站 seal ──


async def test_encrypted_frame_flows_through_pipeline():
    sid, session = SessionStore(3600).create("alice", "alice", time.time() - 120, uid=1)
    original_expiry = session.expires_at
    server_ch = _channel_for(session)
    client_ch = _client_channel(session.token)
    world = _world()
    sh = Shell(world)
    gl = asyncio.create_task(sh.gameloop.run())
    conn = Connection.create(nick="alice", session_id=sid, ws=FakeWS(), channel=server_ch, session=session)
    rx = asyncio.create_task(run_receiver(conn, sh.conns, sh.inbox, sh.timer, _sm(), world, sh.persist))
    try:
        # 初始 Connect(alice 预置在房在线)→ 顶替快照;等它先 seal 出去(sent_bytes[0])
        await _settle(lambda: len(conn.ws.sent_bytes) >= 1)
        assert session.expires_at == original_expiry
        conn.ws.feed_bytes(client_ch.seal(b'{"type":"sit_down","seat":0}'))  # 客户端加密一帧
        await _settle(lambda: len(conn.ws.sent_bytes) >= 2)
        assert session.expires_at > original_expiry and session.channel is server_ch
        assert world.rooms["r1"].users_in_room["alice"] is UserStatus.SITTING_IN  # reduce 真改 world(帧被正确解密)
        decoded = _open_ordered(client_ch, conn.ws.sent_bytes)  # 按序解密两帧
        StateSnapshot.model_validate_json(decoded[0])  # 首帧 = 顶替快照
        status = UserStatusChanged.model_validate_json(decoded[1])  # 次帧 = sit_down 响应
        assert status.status is UserStatus.SITTING_IN and status.seat_position == 0
    finally:
        await _shutdown(rx, gl)


async def test_forged_frame_closes_connection_and_posts_disconnect():
    # 伪造/损坏帧(MAC 验不过)= 安全信号:Receiver 关 ws(4400)+ 退出;当前连接 → finally 投 Disconnect。
    token = secrets.token_bytes(32)
    server_ch = SecureChannel.derive(token, _MAX)
    world = _world()
    sh = Shell(world)  # 不起 gameloop:让 Connect/Disconnect 留在 inbox 供断言
    conn = Connection.create(nick="alice", session_id="s1", ws=FakeWS(), channel=server_ch)
    rx = asyncio.create_task(run_receiver(conn, sh.conns, sh.inbox, sh.timer, _sm(), world, sh.persist))
    await _settle(lambda: sh.conns.is_current(conn))  # 已登记
    conn.ws.feed_bytes(secrets.token_bytes(64))  # 结构合法(64B)但 MAC 必不过 → bad_mac
    await _settle(lambda: rx.done())
    try:
        assert rx.done() and rx.exception() is None  # 干净退出
        assert conn.ws.closed and conn.ws.close_code == 4400  # 拒帧即关连接
        assert not sh.conns.is_current(conn)  # finally unregister
        cmds = sh.inbox_drain()
        assert any(isinstance(c, Connect) for c in cmds)  # 起始 Connect
        assert any(isinstance(c, Disconnect) and c.nick == "alice" for c in cmds)  # 关连接投 Disconnect(当前连接)
    finally:
        await _shutdown(rx)


# ── 会话信道缓存 + 逐会话 seq(跨重连挡重放)──


def test_channel_for_caches_on_session():
    # _channel_for 首次派生并缓存在 Session 上,再取复用同一实例(seq 逐会话连续,不逐连接重置)。
    _, session = SessionStore(gameconfig.SESSION_TTL_SECONDS).create("alice", "alice", time.time(), uid=1)
    token = session.token
    assert session.channel is None
    ch1 = _channel_for(session)
    assert session.channel is ch1  # 缓存
    assert _channel_for(session) is ch1  # 复用,不重派生
    # 密钥源自会话 token:同 token 的客户端信道封帧,服务端信道能解
    client = _client_channel(token)
    assert ch1.open(client.seal(b"hi")) == b"hi"


def test_replay_across_reconnect_blocked_by_session_seq():
    # 逐会话 seq 的价值:重连复用同一会话信道 ⇒ 旧帧 seq 不新被 stale_seq 挡(若逐连接重置则可重放)。
    _, session = SessionStore(gameconfig.SESSION_TTL_SECONDS).create("alice", "alice", time.time(), uid=1)
    token = session.token
    client = _client_channel(token)
    server_ch = _channel_for(session)  # 首连
    frame1 = client.seal(b'{"type":"leave_room"}')
    assert server_ch.open(frame1) == b'{"type":"leave_room"}'  # 首连收下,server _in_seq→1
    # 「重连」:同 sid → _channel_for 复用同一信道实例(非重派生)
    server_reconnect = _channel_for(session)
    assert server_reconnect is server_ch
    try:
        server_reconnect.open(frame1)  # 重放捕获的旧帧
        assert False, "replayed frame should be rejected"
    except Exception as e:
        assert getattr(e, "reason", None) == "stale_seq"  # seq ≤ 已见 → 拒(逐会话连续 seq 兜住)


# ── 端点布线(/ws 握手)──


def _ws_endpoint(app):
    # 取 /ws 的原始 handler(FastAPI ws 路由 .endpoint 是用户函数;同 test_login 取 POST handler)。
    routes = [r for r in app.routes if getattr(r, "path", None) == "/ws"]
    assert len(routes) == 1, "/ws 路由应恰好注册一条"
    return routes[0].endpoint


def test_secure_ws_route_registered_and_plaintext_one_is_gone():
    # create_app 只注册加密端点 /ws。明文 `/dev/ws?nick=` 已于 0086 退役——它无鉴权,握手只看
    # ?nick= 是不是 dev 用户名,谁连上都能冒充那个身份收发命令。这条断言是退役的回归护栏:
    # 谁要是把它加回来(哪怕只为「本地方便」),这里就红。
    app = create_app()
    ws_paths = {getattr(r, "path", None) for r in app.routes}
    assert "/ws" in ws_paths
    assert "/dev/ws" not in ws_paths


async def test_secure_ws_unknown_sid_rejected():
    # 未知/过期/伪 sid → 查会话 None → accept 后关闭码 4401 拒,绝不建 Connection(connection.md 步 1)。
    app = create_app()
    shell = app.state.shell  # session_store 空(未 create 任何会话)
    ws = FakeWS()
    await _ws_endpoint(app)(ws, sid="bogus-sid")  # 直调 handler(显式 sid 覆盖 Query 默认)
    assert ws.accepted and ws.closed and ws.close_code == 4401  # 先 accept 再拒
    assert shell.conns.online_nicks() == set()  # 未建/登记任何连接


async def test_secure_ws_valid_sid_builds_encrypted_connection(monkeypatch):
    async def identity(_sm, name):
        return (1, name)

    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", identity)
    # 有效 sid → 查会话 → get-or-derive 会话信道 → 建 Connection(channel 非 None)→ run_receiver 登记。
    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "alice", time.time(), uid=1, confirmed=False)
    ws = ProvingWS(sid, session)
    task = asyncio.create_task(_ws_endpoint(app)(ws, sid=sid))
    try:
        await _settle(lambda: shell.conns.get("alice") is not None)  # 连接已登记
        conn = shell.conns.get("alice")
        assert conn is not None and conn.channel is not None  # 加密连接(非明文)
        assert conn.uid == 1 and conn.account == "alice"
        assert session.confirmed and ws.sent_bytes[1] == ws.expected_ready
        assert conn.channel is session.channel  # 引用会话信道(_channel_for 缓存,跨重连复用)
        assert ws.accepted and not ws.closed  # 已 accept、未被拒
    finally:
        await ws.close()  # 唤醒 receive_bytes → run_receiver 干净退出
        await _shutdown(task)


async def test_ws_rejects_stale_identity_before_displacing_any_connection(monkeypatch):
    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "seat", time.time(), uid=1)
    _, live = shell.session_store.create("alice", "seat", time.time(), uid=1)
    original = Connection.create("seat", "other", FakeWS(), session=live)
    shell.conns.register(original)

    async def identity(_sm, name):
        assert name == "alice"
        return 2, "seat"

    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", identity)
    ws = ProvingWS(sid, session)
    await _ws_endpoint(app)(ws, sid=sid)
    assert ws.closed and ws.close_code == 4401
    assert shell.conns.get("seat") is original and shell.inbox.empty()


@pytest.mark.parametrize("case", ["bad-tag", "truncated", "business", "wrong-sid", "stale-challenge", "timeout", "text"])
async def test_sid_without_valid_proof_never_touches_live_connection_or_sequence(case, monkeypatch):
    identity = AsyncMock()
    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", identity)
    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "seat", time.time(), uid=1)
    original = Connection.create("seat", sid, FakeWS(), session=session, channel=_channel_for(session))
    shell.conns.register(original)
    ws = FakeWS()
    if case == "timeout":
        monkeypatch.setattr(gameconfig.config, "WS_HANDSHAKE_SECONDS", 0.05)
    task = asyncio.create_task(_ws_endpoint(app)(ws, sid=sid))
    business = _client_channel(session.token).seal(b'{"type":"leave_room"}')
    try:
        assert await _settle(lambda: ws.sent_bytes)
        challenge, = ws.sent_bytes
        assert len(challenge) == 32
        assert shell.conns.is_current(original) and shell.inbox.empty()
        if case == "text":
            ws.feed("hello")
        elif case != "timeout":
            proof, _ = make_proof(session, sid, challenge)
            ws.feed_bytes({
                "bad-tag": proof[:-1] + bytes([proof[-1] ^ 1]),
                "truncated": proof[:-1],
                "business": business,
                "wrong-sid": make_proof(session, sid + "x", challenge)[0],
                "stale-challenge": make_proof(session, sid, bytes(32))[0],
            }[case])
        await asyncio.wait_for(task, 1)
        assert ws.close_code == 4401 and len(ws.sent_bytes) == 1
        assert shell.conns.is_current(original) and not original.ws.closed
        assert original.outbound.empty() and shell.inbox.empty()
        assert original.channel.open(business) == b'{"type":"leave_room"}'
        identity.assert_not_awaited()
    finally:
        await _shutdown(task)


@pytest.mark.parametrize("origin, allowed", [
    ("http://localhost:8000", True),
    ("http://localhost:3000", True),
    ("null", False),
    ("http://localhost:3001", False),
])
async def test_origin_before_sending_challenge(origin, allowed, monkeypatch):
    monkeypatch.setattr("app.config.settings.CORS_ORIGINS", "http://localhost:3000")
    app = create_app()
    sid, _ = app.state.shell.session_store.create("alice", "seat", time.time(), uid=1)
    ws = FakeWS()
    ws.headers = Headers({"origin": origin, "host": "localhost:8000"})
    ws.feed_bytes(b"bad")
    await _ws_endpoint(app)(ws, sid=sid)
    assert ws.close_code == 4401
    assert bool(ws.sent_bytes) is allowed


@pytest.mark.parametrize("stage", ["challenge", "database", "ready"])
async def test_revoked_mid_handshake_cannot_activate_or_displace(stage, monkeypatch):
    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "seat", time.time(), uid=1, confirmed=False)
    _, live = shell.session_store.create("alice", "seat", time.time(), uid=1)
    original = Connection.create("seat", "other", FakeWS(), session=live)
    shell.conns.register(original)

    class RevokingWS(ProvingWS):
        async def send_bytes(self, data):
            await super().send_bytes(data)
            if stage == ("challenge" if len(self.sent_bytes) == 1 else "ready"):
                shell.session_store.revoke(sid)

    async def identity(_sm, name):
        if stage == "database":
            shell.session_store.revoke(sid)
        return (1, "seat")

    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", identity)
    ws = RevokingWS(sid, session)
    await _ws_endpoint(app)(ws, sid=sid)
    assert ws.close_code == 4401 and session.channel is None and not session.confirmed
    assert shell.conns.is_current(original) and not original.ws.closed and shell.inbox.empty()


async def test_invalid_input_and_reconnect_join_do_not_extend_session(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "ONLY_ROOM", "")
    sid, session = SessionStore(3600).create("alice", "alice", time.time() - 120, uid=1)
    expiry = session.expires_at
    conn = Connection.create(nick="alice", session_id=sid, ws=FakeWS(), channel=_channel_for(session), session=session)
    client = _client_channel(session.token)
    world = _world()
    sh = Shell(world)
    rx = asyncio.create_task(run_receiver(conn, sh.conns, sh.inbox, sh.timer, _sm(), world, sh.persist))
    try:
        conn.ws.feed_bytes(client.seal(b'{"type":"unknown"}'))
        conn.ws.feed_bytes(client.seal(b'{"type":"join_room","room":"r1"}'))
        assert await _settle(lambda: sh.inbox.qsize() == 2)  # Connect 和 LoadRoom
        assert session.expires_at == expiry
    finally:
        await _shutdown(rx)


async def test_idle_socket_rechecks_renewed_deadline_and_eventually_expires(monkeypatch):
    from tests.rest._sealed import seal_req

    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "seat", time.time(), uid=1)
    session.expires_at = time.time() + 0.25
    session.absolute_expires_at = time.time() + 0.8
    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", AsyncMock(return_value=(1, "seat")))
    ws = ProvingWS(sid, session)
    task = asyncio.create_task(_ws_endpoint(app)(ws, sid=sid))
    try:
        assert await _settle(lambda: shell.conns.get("seat") is not None)
        original = session.expires_at
        renew = next(route.endpoint for route in app.routes if route.path == "/user/renew")
        await renew(seal_req("/user/renew", sid, session, 1, {}))
        assert session.expires_at == session.absolute_expires_at
        await asyncio.sleep(max(0, original - time.time()) + 0.05)
        assert not ws.closed
        await asyncio.wait_for(task, 2)
        assert ws.close_code == 4401 and shell.conns.get("seat") is None
    finally:
        await _shutdown(task)


@pytest.mark.parametrize("reason", ["revoke", "expiry"])
async def test_idle_socket_closes_even_without_inbound_or_outbound_frames(reason, monkeypatch):
    app = create_app()
    shell = app.state.shell
    sid, session = shell.session_store.create("alice", "seat", time.time(), uid=1)
    if reason == "expiry":
        session.expires_at = time.time() + 0.1
    monkeypatch.setattr("app.shell.lifespan.load_identity_by_name", AsyncMock(return_value=(1, "seat")))
    ws = ProvingWS(sid, session)
    task = asyncio.create_task(_ws_endpoint(app)(ws, sid=sid))
    try:
        assert await _settle(lambda: shell.conns.get("seat") is not None)
        if reason == "revoke":
            assert shell.session_store.revoke(sid)
        await asyncio.wait_for(task, 1)
        assert ws.close_code == 4401
        assert shell.conns.get("seat") is None
    finally:
        await _shutdown(task)
