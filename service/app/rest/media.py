"""所有媒体操作走现有 REST 会话。客户端只提供图片内容或服务端签发的 ID。"""

import asyncio
import base64
import binascii
import json
import math
import os
import re
import secrets
import sys
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.session import SessionStore
from app.db.models import MediaBlob, MediaFavorite, MediaImage, User
from app.rest import media_codec
from app.rest.secure import SecureRequest, SecureResponse, open_media_upload, open_request, seal_for_token, seal_response
from app.shell.ratelimit import TokenBucket

BUILTIN_EMOTES = frozenset({
    "67", "e", "e-le", "e-wu", "giggity", "good-boi", "poker-face", "siu", "buhaoyisi",
    "shenme-jibadan", "keai", "chaoxiao", "deyi", "nule", "womeiku", "qiu", "meibengzhu",
    "kuangxiao", "xiula", "geiwogun", "hangdaowole",
})
_ID = re.compile(r"[am]_[0-9a-f]{24}")


def _busy(seconds: int = 1) -> HTTPException:
    return HTTPException(429, "media busy", headers={"Retry-After": str(seconds)})


class _Gate:
    """先限制在途请求和单用户突发量，再排队，取消等待时及时归还名额。"""

    def __init__(self, parallel: int, capacity: int, burst: int, per_second: float):
        self.slots = asyncio.Semaphore(parallel)
        self.capacity, self.burst, self.per_second = capacity, burst, per_second
        self.active = 0
        self.buckets: OrderedDict[int, TokenBucket] = OrderedDict()

    @asynccontextmanager
    async def take(self, uid: int):
        if self.active >= self.capacity:
            raise _busy()
        at = time.monotonic()
        bucket = self.buckets.pop(uid, None) or TokenBucket.create(self.burst, self.per_second, at)
        self.buckets[uid] = bucket
        if len(self.buckets) > gameconfig.MEDIA_BUCKET_USERS:
            self.buckets.popitem(last=False)
        if not bucket.try_consume(at):
            raise _busy(math.ceil((1 - bucket.tokens) / self.per_second))
        self.active += 1
        try:
            async with self.slots:
                yield
        finally:
            self.active -= 1


def _require(ok: bool) -> None:
    if not ok:
        raise HTTPException(400, "invalid media request")


def _bytes(data: str, kind: str) -> bytes:
    _require(isinstance(data, str) and bool(data))
    limit = gameconfig.MEDIA_STATIC_BYTES if kind == "avatar" else gameconfig.MEDIA_MAX_UPLOAD_BYTES
    if len(data) > (limit + 2) // 3 * 4:
        raise HTTPException(413, "image too large")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "invalid image") from None
    if len(raw) > limit:
        raise HTTPException(413, "image too large")
    return raw


async def _transcode(raw: bytes, kind: str) -> bytes:
    # 固定子进程与参数，不传递数据库地址等服务环境，不创建临时文件。
    env = {"SystemRoot": os.environ["SystemRoot"]} if "SystemRoot" in os.environ else {}
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", str(Path(media_codec.__file__).resolve()), kind,
            json.dumps(gameconfig.config.media_codec_settings()),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
        try:
            async with asyncio.timeout(gameconfig.MEDIA_DECODE_TIMEOUT_SECONDS):
                output, _ = await proc.communicate(raw)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
    except (OSError, TimeoutError):
        raise HTTPException(503, "image processor unavailable") from None
    if proc.returncode == media_codec.INVALID:
        raise HTTPException(400, "invalid image")
    if proc.returncode == media_codec.TOO_LARGE:
        raise HTTPException(413, "image too large")
    limit = gameconfig.MEDIA_STATIC_BYTES if kind == "avatar" else gameconfig.MEDIA_MAX_OUTPUT_BYTES
    if proc.returncode or len(output) > limit or output[:4] != b"RIFF" or output[8:12] != b"WEBP":
        raise HTTPException(503, "image processor unavailable")
    return output


async def emote_exists(sm: async_sessionmaker[AsyncSession], emote: str) -> bool:
    """WS 与收藏共用内置 ID 名单。头像不能当表情发送。"""
    if emote in BUILTIN_EMOTES:
        return True
    if not _ID.fullmatch(emote) or not emote.startswith("m_"):
        return False
    async with sm() as db:
        return await db.scalar(select(MediaImage.id).where(
            MediaImage.id == emote, MediaImage.kind == "emote",
        )) is not None


async def _check_quota(db: AsyncSession, uid: int, kind: str) -> None:
    count = select(func.count()).select_from(MediaImage).where(MediaImage.kind == kind)
    owned = await db.scalar(count.where(MediaImage.owner_uid == uid))
    if kind == "avatar" and owned:
        return  # 替换不增加库存
    if ((kind == "emote" and owned >= gameconfig.MEDIA_EMOTES_PER_USER) or
            await db.scalar(count) >= (gameconfig.MEDIA_MAX_EMOTES if kind == "emote" else gameconfig.MEDIA_MAX_AVATARS)):
        raise HTTPException(409, "media quota reached")


def make_media_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession]],
    sessions: SessionStore,
    now: Callable[[], float] = time.time,
) -> APIRouter:
    router = APIRouter()
    cfg = gameconfig.config
    uploads = _Gate(cfg.MEDIA_UPLOAD_PARALLEL, cfg.MEDIA_UPLOAD_CAPACITY,
                    cfg.MEDIA_UPLOAD_BURST, cfg.MEDIA_UPLOAD_PER_SECOND)
    # 库存检查、替换头像和删除收藏的读改写必须串行，不可配置成并发写。
    writes = _Gate(1, cfg.MEDIA_WRITE_CAPACITY, cfg.MEDIA_WRITE_BURST, cfg.MEDIA_WRITE_PER_SECOND)
    reads = _Gate(cfg.MEDIA_READ_PARALLEL, cfg.MEDIA_READ_CAPACITY, cfg.MEDIA_READ_BURST, cfg.MEDIA_READ_PER_SECOND)
    sealing = CapacityLimiter(cfg.MEDIA_SEAL_PARALLEL)
    opening = CapacityLimiter(cfg.MEDIA_UPLOAD_PARALLEL)

    def current(session, context) -> None:
        if sessions.lookup(context.sid, now()) is not session:
            raise HTTPException(401, "unauthorized")

    @asynccontextmanager
    async def write(session, context):
        async with writes.take(session.uid), get_sessionmaker().begin() as db:
            current(session, context)
            yield db
            current(session, context)  # 会话在等待数据库期间被撤销也回滚

    @router.post("/media/library", response_model=SecureResponse)
    async def library(req: SecureRequest) -> SecureResponse:
        session, ctx, params = open_request(sessions, req, now(), "/media/library")
        _require(not params)
        uid = session.uid
        async with reads.take(uid):
            current(session, ctx)
            async with get_sessionmaker()() as db:
                rows = (await db.execute(
                    select(MediaImage.id, MediaImage.kind, MediaImage.owner_uid, User.nickname)
                    .join(User, User.id == MediaImage.owner_uid)
                    .order_by(MediaImage.created_at.desc(), MediaImage.id).limit(cfg.MEDIA_MAX_AVATARS + cfg.MEDIA_MAX_EMOTES + 1)
                )).all()
                saved = (await db.scalars(
                    select(MediaFavorite.emote).where(MediaFavorite.uid == uid)
                    .order_by(MediaFavorite.emote).limit(cfg.MEDIA_MAX_FAVORITES + 1)
                )).all()
            if (len(rows) > cfg.MEDIA_MAX_AVATARS + cfg.MEDIA_MAX_EMOTES
                    or len(saved) > cfg.MEDIA_MAX_FAVORITES):
                raise HTTPException(503, "media catalog over capacity")
            avatars, emotes, own = [], [], None
            for ident, kind, owner, nickname in rows:
                if kind == "avatar":
                    avatars.append(dict(id=ident, nickname=nickname))
                    if owner == uid:
                        own = ident
                else:
                    emotes.append(dict(id=ident, mine=owner == uid))
            if len(avatars) > cfg.MEDIA_MAX_AVATARS or len(emotes) > cfg.MEDIA_MAX_EMOTES:
                raise HTTPException(503, "media catalog over capacity")
            visible = BUILTIN_EMOTES.union(item["id"] for item in emotes)
            body = dict(avatars=avatars, avatar=own, emotes=emotes, quota=cfg.MEDIA_EMOTES_PER_USER,
                        limits=cfg.client_media_limits(), favorites=[ident for ident in saved if ident in visible])
            current(session, ctx)
            return await to_thread.run_sync(seal_for_token, session.token, ctx, body, limiter=sealing)

    def _seal_image(token, ctx, ident, content):
        body = dict(id=ident, data=base64.b64encode(content).decode("ascii"))
        return seal_for_token(token, ctx, body)

    @router.post("/media/read", response_model=SecureResponse)
    async def read(req: SecureRequest) -> SecureResponse:
        session, ctx, params = open_request(sessions, req, now(), "/media/read")
        ident = params.get("id")
        _require(set(params) == {"id"} and isinstance(ident, str) and bool(_ID.fullmatch(ident)))
        async with reads.take(session.uid):
            current(session, ctx)
            async with get_sessionmaker()() as db:
                content = await db.scalar(select(MediaBlob.content).where(MediaBlob.id == ident))
            if content is None:
                raise HTTPException(404, "image not found")
            current(session, ctx)
            if len(content) > cfg.MEDIA_MAX_READ_BYTES:
                raise HTTPException(413, "stored image exceeds media read limit")
            return await to_thread.run_sync(_seal_image, session.token, ctx, ident, content, limiter=sealing)

    @router.post("/media/upload", response_model=SecureResponse)
    async def upload(req: SecureRequest) -> SecureResponse:
        session, ctx, params = await open_media_upload(sessions, req, now, opening)
        kind = params.get("kind")
        _require(set(params) == {"kind", "data"} and kind in ("avatar", "emote"))
        uid = session.uid
        async with uploads.take(uid):
            current(session, ctx)
            raw = _bytes(params["data"], kind)
            async with get_sessionmaker()() as db:
                await _check_quota(db, uid, kind)
            converted = await _transcode(raw, kind)
            ident = ("a_" if kind == "avatar" else "m_") + secrets.token_hex(12)
            async with write(session, ctx) as db:
                await _check_quota(db, uid, kind)
                if kind == "avatar":
                    await db.execute(delete(MediaImage).where(
                        MediaImage.owner_uid == uid, MediaImage.kind == "avatar",
                    ))
                db.add(MediaImage(id=ident, owner_uid=uid, kind=kind,
                                  created_at=datetime.fromtimestamp(now(), timezone.utc)))
                await db.flush()  # 先写父行，外键校验在 SQLite 与 PostgreSQL 均生效
                db.add(MediaBlob(id=ident, content=converted))
            return seal_response(session, ctx, {"id": ident})

    @router.post("/media/clear-avatar", response_model=SecureResponse)
    async def clear_avatar(req: SecureRequest) -> SecureResponse:
        session, ctx, params = open_request(sessions, req, now(), "/media/clear-avatar")
        _require(not params)
        async with write(session, ctx) as db:
            await db.execute(delete(MediaImage).where(
                MediaImage.owner_uid == session.uid, MediaImage.kind == "avatar",
            ))
        return seal_response(session, ctx, {"status": "ok"})

    @router.post("/media/delete", response_model=SecureResponse)
    async def remove(req: SecureRequest) -> SecureResponse:
        session, ctx, params = open_request(sessions, req, now(), "/media/delete")
        ident = params.get("id")
        _require(set(params) == {"id"} and isinstance(ident, str)
                 and ident.startswith("m_") and bool(_ID.fullmatch(ident)))
        async with write(session, ctx) as db:
            row = await db.get(MediaImage, ident)
            if row is None or row.kind != "emote":
                raise HTTPException(404, "emote not found")
            if row.owner_uid != session.uid:
                raise HTTPException(403, "not the uploader")
            await db.execute(delete(MediaFavorite).where(MediaFavorite.emote == ident))
            await db.delete(row)
        return seal_response(session, ctx, {"status": "ok"})

    @router.post("/media/favorite", response_model=SecureResponse)
    async def favorite(req: SecureRequest) -> SecureResponse:
        session, ctx, params = open_request(sessions, req, now(), "/media/favorite")
        ident, add = params.get("id"), params.get("favorite")
        _require(set(params) == {"id", "favorite"} and isinstance(add, bool) and isinstance(ident, str))
        builtin = ident in BUILTIN_EMOTES
        _require(builtin or (ident.startswith("m_") and bool(_ID.fullmatch(ident))))
        uid = session.uid
        async with write(session, ctx) as db:
            if not builtin:
                row = await db.get(MediaImage, ident)
                if row is None or row.kind != "emote":
                    raise HTTPException(404, "emote not found")
            exists = await db.get(MediaFavorite, (uid, ident))
            if add and exists is None:
                total = await db.scalar(select(func.count()).select_from(MediaFavorite).where(MediaFavorite.uid == uid))
                if total >= cfg.MEDIA_MAX_FAVORITES:
                    raise HTTPException(409, "favorite quota reached")
                db.add(MediaFavorite(uid=uid, emote=ident))
            elif not add and exists is not None:
                await db.delete(exists)
        return seal_response(session, ctx, {"status": "ok"})

    return router
