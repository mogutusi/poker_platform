"""媒体接口通过真实 REST 信封调用。只用合成图和内存数据库。"""

import asyncio
import base64
import itertools
import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import Image, PngImagePlugin
from sqlalchemy import event, func, select, update

from app import gameconfig
from app.auth.session import SessionStore
from app.core.commands import RitVote, SendEmote
from app.core.events import Persist
from app.core.records import HandRecordWrite
from app.rest.body_limit import BodyLimit
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.models import MediaBlob, MediaFavorite, MediaImage, User
from app.db.orm_persister import OrmPersister
from app.rest import media
from app.rest.leaderboard import make_leaderboard_router
from tests.builders import run
from tests.core.test_rit_bounty_admin import allin_on_flop
from tests.rest._sealed import MAX_FRAME, T0, TTL, call, open_resp, seal_req


@pytest.fixture
async def api():
    engine = make_engine("sqlite+aiosqlite://")
    await create_all(engine)
    sm = make_sessionmaker(engine)
    sessions = SessionStore(TTL)
    router = media.make_media_router(lambda: sm, sessions, now=lambda: T0)
    endpoints = {r.path: r.endpoint for r in router.routes}
    identities = {}
    counters = {}
    async with sm.begin() as db:
        for uid, name in enumerate(("alice", "bob", "carol", "dan"), 1):
            db.add(User(id=uid, nickname=name, name=name, points=10))
            identities[name] = sessions.create(name, name, T0, uid=uid)
            counters[name] = itertools.count(1)

    async def post(action, who="alice", **params):
        path = "/media/" + action
        return await call(path, endpoints[path], *identities[who], params, next(counters[who]))

    try:
        yield SimpleNamespace(post=post, engine=engine, sm=sm, sessions=sessions,
                              identities=identities, endpoints=endpoints, counters=counters)
    finally:
        await engine.dispose()


def encode(value):
    return base64.b64encode(value).decode("ascii")


def picture(fmt="PNG", size=(320, 240), animated=False):
    source = Image.new("RGBA", size, (12, 34, 56, 175))
    params = {}
    if animated:
        params.update(save_all=True, append_images=[Image.new("RGBA", size, "red")], duration=50)
    if fmt == "PNG":
        params["pnginfo"] = PngImagePlugin.PngInfo()
        params["pnginfo"].add_text("Comment", "private-marker")
    elif fmt in ("JPEG", "WEBP"):
        metadata = Image.Exif()
        metadata[270] = "private-marker"
        params["exif"] = metadata
        if fmt == "JPEG":
            source = source.convert("RGB")
    buf = BytesIO()
    source.save(buf, format=fmt, **params)
    return buf.getvalue()


async def rejected(status, awaitable):
    with pytest.raises(HTTPException) as err:
        await awaitable
    assert err.value.status_code == status
    if status == 429:
        assert err.value.headers["Retry-After"] == "1"


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
async def test_decoded_and_reencoded_without_metadata(api, fmt):
    original = picture(fmt)
    uploaded = await api.post("upload", kind="emote", data=encode(original))
    ident = uploaded["id"]
    assert re.fullmatch("m_[a-f0-9]{24}", ident)
    assert await media.emote_exists(api.sm, ident)
    image = await api.post("read", "bob", id=ident)
    assert image["id"] == ident
    raw = base64.b64decode(image["data"], validate=True)
    assert raw != original and len(raw) <= 40960 and b"private-marker" not in raw
    with Image.open(BytesIO(raw)) as parsed:
        parsed.load()
        assert parsed.format == "WEBP" and parsed.size == (256, 192)
        assert "exif" not in parsed.info and "icc_profile" not in parsed.info and "xmp" not in parsed.info
        if fmt != "JPEG":
            assert parsed.mode == "RGBA" and parsed.getpixel((0, 0))[3] == 175
    async with api.sm() as db:
        assert (await db.get(MediaBlob, ident)).content == raw
        assert (await db.get(MediaImage, ident)).owner_uid == 1


async def test_uploaded_emote_usage_belongs_to_sender_and_survives_deletion_and_replay(api):
    ident = (await api.post("upload", "alice", kind="emote", data=encode(picture())))["id"]
    assert await media.emote_exists(api.sm, ident)
    world, _ = allin_on_flop()
    for uid, nick in enumerate(("A", "B"), 1):
        world.users[nick] = replace(world.users[nick], uid=uid)
    for emote in (ident, "67", ident):
        world, _, err = run(world, SendEmote(origin="B", emote=emote))
        assert err is None
    await api.post("delete", "alice", id=ident)
    _, events, err = run(world, RitVote(origin="B", agree=False))
    assert err is None
    hand = next(e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, HandRecordWrite))
    record = replace(hand, end_time=datetime.now(timezone.utc))
    writer = OrmPersister(api.sm)
    for _ in range(2):
        async with api.sm.begin() as db:
            await writer._insert_hand_record(db, record)
    router = make_leaderboard_router(lambda: api.sm, api.sessions, now=lambda: T0)
    path = "/leaderboard/stats"
    endpoint = next(r.endpoint for r in router.routes if r.path == path)
    for nickname, expected in (("alice", []), ("bob", [{"emote": ident, "count": 2}, {"emote": "67", "count": 1}])):
        result = await call(path, endpoint, *api.identities["carol"], {"emote_usage": True, "nickname": nickname},
                            next(api.counters["carol"]))
        assert result["entries"] == expected


async def test_library_has_no_blobs_favorites_are_private_and_delete_cleans_all(api):
    ident = (await api.post("upload", kind="emote", data=encode(picture())))["id"]
    assert await media.emote_exists(api.sm, "67")
    assert not await media.emote_exists(api.sm, "unknown")
    for _ in range(2):
        await api.post("favorite", "bob", id=ident, favorite=True)
        await api.post("favorite", "bob", id="67", favorite=True)
    statements = []
    event.listen(api.engine.sync_engine, "before_cursor_execute",
                 lambda _c, _cur, stmt, *_: statements.append(stmt.lower()))
    mine = await api.post("library")
    theirs = await api.post("library", "bob")
    assert mine == dict(avatars=[], avatar=None, emotes=[{"id": ident, "mine": True}], favorites=[], quota=20,
                        limits=gameconfig.config.client_media_limits())
    assert theirs["emotes"] == [{"id": ident, "mine": False}]
    assert set(theirs["favorites"]) == {ident, "67"}
    assert not any("mediablob" in stmt for stmt in statements)
    await rejected(403, api.post("delete", "bob", id=ident))
    await rejected(400, api.post("delete", id="67"))
    await api.post("delete", id=ident)
    assert not await media.emote_exists(api.sm, ident)
    await rejected(404, api.post("read", id=ident))
    await rejected(404, api.post("favorite", id=ident, favorite=True))
    assert (await api.post("library", "bob"))["favorites"] == ["67"]
    for _ in range(2):
        await api.post("favorite", "bob", id="67", favorite=False)
    async with api.sm() as db:
        for model in (MediaImage, MediaBlob, MediaFavorite):
            assert await db.scalar(select(func.count()).select_from(model)) == 0


async def test_avatar_replacement_removal_and_rename_are_bound_to_uid(api):
    data = encode(picture())
    first = (await api.post("upload", kind="avatar", data=data))["id"]
    assert re.fullmatch("a_[a-f0-9]{24}", first)
    assert not await media.emote_exists(api.sm, first)
    await rejected(400, api.post("favorite", "bob", id=first, favorite=True))
    await rejected(400, api.post("delete", id=first))
    await rejected(400, api.post("clear-avatar", "bob", uid=1))
    await api.post("clear-avatar", "bob")
    raw = base64.b64decode((await api.post("read", "bob", id=first))["data"])
    with Image.open(BytesIO(raw)) as image:
        assert image.size == (160, 160)
    async with api.sm.begin() as db:
        await db.execute(update(User).where(User.id == 1).values(nickname="新昵称"))
    second = (await api.post("upload", kind="avatar", data=data))["id"]
    assert first != second
    await rejected(404, api.post("read", id=first))
    assert (await api.post("library"))["avatar"] == second
    other = await api.post("library", "bob")
    assert other["avatar"] is None and other["avatars"] == [{"nickname": "新昵称", "id": second}]
    await api.post("clear-avatar")
    await rejected(404, api.post("read", id=second))


@pytest.mark.parametrize("fmt,animated", [("GIF", False), ("GIF", True), ("WEBP", True)])
async def test_animations_sanitized_for_emotes_only(api, fmt, animated):
    raw = picture(fmt, animated=animated)
    await rejected(400, api.post("upload", kind="avatar", data=encode(raw)))
    ident = (await api.post("upload", kind="emote", data=encode(raw)))["id"]
    clean = base64.b64decode((await api.post("read", "bob", id=ident))["data"])
    assert b"private-marker" not in clean
    with Image.open(BytesIO(clean)) as parsed:
        assert parsed.format == "WEBP" and parsed.n_frames == (2 if animated else 1)
        assert max(parsed.size) <= gameconfig.MEDIA_EMOTE_SIDE
        for i in range(parsed.n_frames):
            parsed.seek(i)
            parsed.load()
            if animated:
                assert parsed.info["duration"] == 50


async def test_apng_is_not_accepted(api):
    await rejected(400, api.post("upload", kind="emote", data=encode(picture("PNG", animated=True))))
    assert not (await api.post("library"))["emotes"]


@pytest.mark.parametrize("setting,limit", [
    ("MEDIA_MAX_FRAMES", 1), ("MEDIA_MAX_DURATION_MS", 99), ("MEDIA_MAX_TOTAL_PIXELS", 153599),
    ("MEDIA_MAX_SIDE", 319), ("MEDIA_MAX_UPLOAD_BYTES", 100),
])
async def test_animation_limits_apply_to_decoder_and_http_metadata(api, monkeypatch, setting, limit):
    monkeypatch.setattr(gameconfig.config, setting, limit)
    assert (await api.post("library"))["limits"][setting.removeprefix("MEDIA_").lower()] == limit
    await rejected(413, api.post("upload", kind="emote", data=encode(picture("GIF", animated=True))))
    assert not (await api.post("library"))["emotes"]


async def test_limits_and_strict_shapes_no_filename_url_or_user_id(api):
    example = encode(picture())
    for extra in (dict(name="pic"), dict(url="file:///a"), dict(uid=2), dict(id="a")):
        await rejected(400, api.post("upload", kind="avatar", data=example, **extra))
    for data in ("", [], "data:image/png;base64," + example, encode(b"<svg/>"), encode(picture()[:48])):
        await rejected(400, api.post("upload", kind="avatar", data=data))
    for blob in (bytes(40961), picture(size=(1025, 1)), picture(size=(1, 1025))):
        await rejected(413, api.post("upload", kind="avatar", data=encode(blob)))
    await rejected(400, api.post("favorite", id="67", favorite=1))
    await rejected(400, api.post("favorite", id="arbitrary", favorite=True))
    await rejected(400, api.post("read", id="../../etc"))
    await rejected(400, api.post("library", uid=2))
    assert not (await api.post("library"))["avatars"]


async def test_replay_wrong_route_and_expired_session_do_not_read_media(api):
    sid, session = api.identities["alice"]
    path = "/media/library"
    req = seal_req(path, sid, session, 1, {})
    await rejected(401, api.endpoints["/media/clear-avatar"](req))
    await api.endpoints[path](req)
    await rejected(401, api.endpoints[path](req))
    api.sessions.revoke(sid)
    await rejected(401, api.post("read", id="m_" + "1" * 24))


async def test_concurrent_quota_and_duplicate_favorites(api, monkeypatch):
    monkeypatch.setattr(gameconfig.config, "MEDIA_EMOTES_PER_USER", 1)
    monkeypatch.setattr(gameconfig.config, "MEDIA_MAX_EMOTES", 2)
    monkeypatch.setattr(gameconfig.config, "MEDIA_MAX_FAVORITES", 1)
    monkeypatch.setattr(gameconfig.config, "MEDIA_MAX_AVATARS", 1)
    data = encode(picture())
    tasks = [api.post("upload", kind="emote", data=data) for _ in range(2)]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert sum(isinstance(r, HTTPException) and r.status_code == 409 for r in results) == 1
    ident = next(r["id"] for r in results if isinstance(r, dict))
    await api.post("upload", "bob", kind="emote", data=data)
    await rejected(409, api.post("upload", "carol", kind="emote", data=data))
    await api.post("favorite", id=ident, favorite=True)
    await api.post("favorite", id=ident, favorite=True)
    await rejected(409, api.post("favorite", id="67", favorite=True))
    await api.post("upload", kind="avatar", data=data)
    await rejected(409, api.post("upload", "bob", kind="avatar", data=data))
    await api.post("upload", kind="avatar", data=data)  # 头像库满仍可替换自己那一张


async def test_decoder_is_serial_bounded_and_revocation_during_processing_writes_nothing(api, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    jobs = 0

    async def staged(_raw, _kind):
        nonlocal jobs
        jobs += 1
        started.set()
        await release.wait()
        return picture("WEBP")

    monkeypatch.setattr(media, "_transcode", staged)

    def send(name):
        return api.post("upload", name, kind="emote", data=encode(picture()))

    pending = [asyncio.create_task(send("alice"))]
    try:
        await asyncio.wait_for(started.wait(), 1)
        pending.extend(asyncio.create_task(send(name)) for name in ("bob", "carol"))
        await asyncio.sleep(0)
        await rejected(429, send("dan"))
        assert jobs == 1
        pending[1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending[1]
        api.sessions.revoke(api.identities["alice"][0])
        release.set()
        await rejected(401, pending[0])
        await pending[2]
        await send("dan")
        assert jobs == 3
        assert len((await api.post("library", "bob"))["emotes"]) == 2
    finally:
        release.set()
        await asyncio.gather(*pending, return_exceptions=True)


async def test_full_catalog_stays_within_existing_rest_frame_and_real_limits(api):
    # 头像昵称按 50 个非 BMP 字符计算，覆盖 JSON 转义后最大的字节数。
    moment = datetime.fromtimestamp(T0, timezone.utc)
    async with api.sm.begin() as db:
        for uid in range(10, 58):
            db.add(User(id=uid, nickname=chr(0x1F600 + uid) * 50, name="dense" + str(uid), points=0))
        await db.flush()
        for uid in range(10, 58):
            db.add(MediaImage(id=f"a_{uid:024x}", owner_uid=uid, kind="avatar", created_at=moment))
        for i in range(300):
            db.add(MediaImage(id=f"m_{i:024x}", owner_uid=10 + i // 20, kind="emote", created_at=moment))
            if i < 100:
                db.add(MediaFavorite(uid=1, emote=f"m_{i:024x}"))
    sid, session = api.identities["alice"]
    path = "/media/library"
    resp = await api.endpoints[path](seal_req(path, sid, session, next(api.counters["alice"]), {}))
    frame_bytes = len(bytes.fromhex(resp.frame))
    assert frame_bytes <= MAX_FRAME
    _, payload = open_resp(path, sid, session, resp)
    assert [len(payload[k]) for k in ("avatars", "emotes", "favorites")] == [48, 300, 100]
    await rejected(409, api.post("upload", "bob", kind="avatar", data=encode(picture())))
    await rejected(409, api.post("upload", "bob", kind="emote", data=encode(picture())))
    await rejected(409, api.post("favorite", id="67", favorite=True, who="alice"))


def test_builtin_ids_match_browser():
    source = Path(__file__).resolve().parents[3] / "frontend/src/utils/memes.ts"
    ids = re.findall(r'^\s*\{\s*id:\s*"([^"]+)"', source.read_text(encoding="utf-8"), flags=re.M)
    assert set(ids) == media.BUILTIN_EMOTES


async def test_queue_cancellation_releases_capacity_and_retry_matches_per_uid_rate(monkeypatch):
    now = 0.0
    monkeypatch.setattr(media, "time", SimpleNamespace(monotonic=lambda: now))
    gate = media._Gate(parallel=1, capacity=2, burst=1, per_second=0.2)

    async def enter(uid):
        async with gate.take(uid):
            assert gate.active == 1

    async with gate.take(1):
        pending = asyncio.create_task(enter(2))
        await asyncio.sleep(0)
        await rejected(429, enter(3))
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert gate.active == 1
    await enter(3)
    with pytest.raises(HTTPException) as busy:
        await enter(1)
    assert busy.value.status_code == 429 and busy.value.headers["Retry-After"] == "5"
    now += 5
    await enter(1)


MEMES = Path(__file__).resolve().parents[3] / "frontend/public/memes"


async def test_every_shipped_webp_reencodes_as_emote_preserving_animation():
    for ident in sorted(media.BUILTIN_EMOTES):
        raw = (MEMES / f"{ident}.webp").read_bytes()
        out = await media._transcode(raw, "emote")
        with Image.open(BytesIO(raw)) as original, Image.open(BytesIO(out)) as parsed:
            assert parsed.format == "WEBP" and parsed.n_frames == original.n_frames, ident
            assert len(out) <= gameconfig.MEDIA_MAX_OUTPUT_BYTES


async def test_large_emote_round_trip_uses_only_upload_and_image_read_budget(api):
    raw = (MEMES / "e-wu.webp").read_bytes()
    sid, session = api.identities["alice"]
    upload = "/media/upload"
    req = seal_req(upload, sid, session, next(api.counters["alice"]), dict(kind="emote", data=encode(raw)))
    assert 2 * MAX_FRAME < len(req.frame) <= 2 * gameconfig.config.media_upload_frame_bytes
    await rejected(401, api.endpoints["/media/library"](req))
    resp = await api.endpoints[upload](req)
    await rejected(401, api.endpoints[upload](req))
    _, uploaded = open_resp(upload, sid, session, resp)
    read = "/media/read"
    query = seal_req(read, sid, session, next(api.counters["alice"]), uploaded)
    resp = await api.endpoints[read](query)
    limit = ((gameconfig.MEDIA_MAX_READ_BYTES + 2) // 3) * 4 + gameconfig.HTTP_BODY_HEADER_BYTES
    _, data = open_resp(read, sid, session, resp, max_frame=limit)
    clean = base64.b64decode(data["data"], validate=True)
    assert data["id"] == uploaded["id"]
    assert gameconfig.MEDIA_STATIC_BYTES < len(clean) <= gameconfig.MEDIA_MAX_OUTPUT_BYTES
    with Image.open(BytesIO(clean)) as parsed, Image.open(BytesIO(raw)) as original:
        assert parsed.n_frames == original.n_frames > 1 and parsed.format == "WEBP"


async def test_media_upload_http_limit_is_isolated_and_enforced_with_chunked_transfer(monkeypatch):
    statuses = []

    async def app(scope, receive, send):
        assert (await receive())["body"] == b"x" * size
        await send({"status": 200})

    async def send(message):
        if "status" in message:
            statuses.append(message["status"])

    async def receive():
        return {"type": "http.request", "body": b"x" * size, "more_body": False}

    guard = BodyLimit(app)
    size = guard.limit + 1
    for path in ("/media/upload", "/media/library", "/user/login", "/media/upload/"):
        await guard({"type": "http", "method": "POST", "headers": [], "path": path}, receive, send)
    assert statuses == [200, 413, 413, 413]
    scope = {"type": "http", "method": "POST", "headers": [], "path": "/media/upload"}
    size = guard.upload_limit + 1
    await guard(scope, receive, send)
    assert statuses[-1] == 413
    monkeypatch.setattr(gameconfig.config, "MEDIA_UPLOAD_CAPACITY", 1)
    waiting = asyncio.Event()
    async def blocked():
        waiting.set()
        await asyncio.Event().wait()

    pending = asyncio.create_task(guard(scope, blocked, send))
    await waiting.wait()
    try:
        await guard(scope, receive, send)
        assert statuses[-1] == 429
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert guard._uploads == 0


def test_media_env_settings_are_validated_and_shared(monkeypatch):
    monkeypatch.setenv("MEDIA_AVATAR_SIDE", "112")
    monkeypatch.setenv("MEDIA_PAGE_SIZE", "10")
    cfg = gameconfig.GameConfig(_env_file=gameconfig._ENV_DIR / "poker.env.example")
    assert cfg.client_media_limits()["avatar_side"] == cfg.media_codec_settings()["avatar_side"] == 112
    assert cfg.client_media_limits()["page_size"] == 10
    assert cfg.media_upload_frame_bytes > cfg.MEDIA_MAX_UPLOAD_BYTES * 4 // 3
    for bad in [dict(MEDIA_UPLOAD_CAPACITY=1, MEDIA_UPLOAD_PARALLEL=2), dict(MEDIA_MAX_AVATARS=1000),
                dict(MEDIA_STATIC_BYTES=500000, MEDIA_MAX_OUTPUT_BYTES=400000),
                dict(MEDIA_MAX_READ_BYTES=1048577), dict(MEDIA_WEBP_QUALITY_STEPS=[98, 101])]:
        with pytest.raises(ValueError):
            gameconfig.GameConfig(_env_file=gameconfig._ENV_DIR / "poker.env.example", **bad)


async def test_ws_accepts_only_builtin_and_live_uploaded_emotes(api):
    from app.core.errors import ErrorCode
    from app.shell.receiver import _frame_to_command
    from tests.shell._fakes import drain, make_conn

    async def send(ident, accepted):
        conn = make_conn("bob")
        raw = json.dumps({"type": "send_emote", "emote": ident})
        cmd = await _frame_to_command(conn, raw, None, None, api.sm, None)
        if accepted:
            assert cmd.emote == ident
        else:
            assert cmd is None and drain(conn)[0].code is ErrorCode.INVALID_MESSAGE

    ident = (await api.post("upload", kind="emote", data=encode(picture())))["id"]
    await send("nule", True)
    await send(ident, True)
    await send("a_" + "0" * 24, False)
    await send("future_asset", False)
    await api.post("delete", id=ident)
    await send(ident, False)


async def test_old_unversioned_development_media_keeps_rows_and_accepts_larger_images(api):
    ident = (await api.post("upload", kind="emote", data=encode(picture())))["id"]
    async with api.engine.begin() as conn:
        await conn.exec_driver_sql("ALTER TABLE mediablob RENAME TO old_mediablob")
        await conn.exec_driver_sql("""
            CREATE TABLE mediablob (
              id VARCHAR(26) PRIMARY KEY REFERENCES mediaimage(id) ON DELETE CASCADE,
              content BLOB NOT NULL,
              CONSTRAINT ck_mediablob_bytes CHECK (length(content) BETWEEN 1 AND 40960)
            )
        """)
        await conn.exec_driver_sql("INSERT INTO mediablob SELECT * FROM old_mediablob")
        await conn.exec_driver_sql("DROP TABLE old_mediablob")
    await create_all(api.engine)
    async with api.sm.begin() as db:
        img = await db.get(MediaBlob, ident)
        assert img.content[:4] == b"RIFF"
        img.content = (MEMES / "e-wu.webp").read_bytes()
    await api.post("delete", id=ident)
    async with api.sm() as db:
        assert await db.get(MediaBlob, ident) is None
