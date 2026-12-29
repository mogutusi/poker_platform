# REST 登录端点(POST /user/login;P5 加密信道入口,见 docs/auth.md §登录握手 / changes/0057/0059)。
# 请求 {name, frame} → 认证客户端、校验密码及时效 → 创建待确认会话。
# 响应 {frame} 绑定本次登录的账号、时间、nonce 和请求摘要。首次 REST/WS 验证后激活。
# 认证失败统一 401。正在处理、排队已满或冷却期返回 429 和 Retry-After。
# 重放守卫(0063):信封 内带 ts + client_nonce —— freshness 窗(LOGIN_REPLAY_WINDOW_SECONDS)+ 窗口内 nonce 去重。
# 双钥轮换(0066):不带 key_version,服务器先试 k_cur、败再试宽限内 k_prev(用户手输密钥无从知版本);
# k_prev 命中 → 响应 rotate=true 提示尽快换新钥;响应必须用**匹配到的那把**加密(旧钥客户端解不开新钥密文)。
# 本端点是引导信道的入口,登录前无会话密钥,故它走 HTTP JSON、不套 0058 会话信封。

import asyncio
import json
import logging
import re
import time
from contextlib import suppress
from typing import Callable, TypeVar

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.channel import seal_envelope
from app.auth.credentials import LOGIN_MAX_BYTES, LOGIN_PROTOCOL, LOGIN_ROUTE, login_keys, read_login
from app.auth.nonce import NonceCache
from app.auth.passwords import verify_password
from app.auth.session import SessionStore
from app.db.queries import LoginUser, load_user_for_login
from app.rest.cpu import run_cpu
from app.rest.login_limit import LoginLimit, busy

log = logging.getLogger(__name__)
_T = TypeVar("_T")


async def _login_cpu(func: Callable[..., _T], *args: object) -> _T:
    # Task.cancel() 无法终止已经启动的同步计算。等它结束再释放全局和同账号名额，
    # 并将取消传回请求，避免客户端断开后签发会话。
    work = asyncio.create_task(run_cpu(func, *args))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        with suppress(Exception):
            await work
        raise


class LoginRequest(BaseModel):
    name: str  # 登录账号(明文,非秘密;服务器据此选 K_user)
    frame: str


class LoginResponse(BaseModel):
    frame: str


def make_login_router(
    get_sessionmaker: Callable[[], async_sessionmaker[AsyncSession]],
    session_store: SessionStore,
    now: Callable[[], float] = time.time,
    *, clock: Callable[[], float] = time.monotonic,
) -> APIRouter:
    # 迟绑 sessionmaker(setup() 前已建);session_store 为 shell 单例;now 可注入(测试确定 exp)。
    # nonce 去重缓存活在本 router(单 create_app 单实例;重启清空 → freshness 窗内旧包可复活一次,记档接受,0063)。
    nonce_cache = NonceCache()
    rejected = NonceCache()  # 错密码只记原包摘要，不能提前占用成功登录的 nonce。
    limit = LoginLimit(clock)
    router = APIRouter()

    @router.post("/user/login", response_model=LoginResponse)
    async def login(req: LoginRequest) -> LoginResponse:
        # 限制键长度并先筛掉明显无效的输入，不占用查询和计算名额。
        try:
            if not 1 <= len(req.name) <= 15 or re.search(r"[\x00\ud800-\udfff]", req.name):
                raise ValueError
            if len(req.frame) > 2 * LOGIN_MAX_BYTES:
                raise ValueError
            frame = bytes.fromhex(req.frame)
            if len(frame) < 64 or len(frame) % 16:
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=401, detail="login failed") from None
        async with limit.admit(req.name):
            return await check(req.name, frame)

    async def lookup(name: str) -> LoginUser | None:
        try:
            return await load_user_for_login(get_sessionmaker(), name)
        except Exception:
            log.exception("login: user lookup failed")
            raise HTTPException(status_code=401, detail="login failed") from None

    async def check(name: str, frame: bytes) -> LoginResponse:
        user = await lookup(name)
        if user is None or user.hash_password is None:
            raise HTTPException(status_code=401, detail="login failed")
        matched_key, rotate = user.k_cur, False
        attempt = await _login_cpu(read_login, user.k_cur, name, frame)
        if attempt is None and user.k_prev is not None and user.k_prev_until is not None and now() <= user.k_prev_until:
            attempt = await _login_cpu(read_login, user.k_prev, name, frame)
            matched_key, rotate = user.k_prev, True
        if attempt is None or matched_key is None or (
            not gameconfig.DEV_SEED_USERS and bytes.fromhex(matched_key) == bytes.fromhex(gameconfig.DEMO_KUSER)
        ):
            raise HTTPException(status_code=401, detail="login failed")

        window = gameconfig.LOGIN_REPLAY_WINDOW_SECONDS
        checked_at = now()
        if (
            abs(checked_at - attempt.ts) > window
            or nonce_cache.contains(name, attempt.client_nonce, checked_at)
            or rejected.contains(name, attempt.request_hash, checked_at)
        ):
            raise HTTPException(status_code=401, detail="login failed")

        # 两种结果都必须可去重。容量不足时不能退化为只验证密码却不记失败。
        if nonce_cache.full(checked_at) or rejected.full(checked_at):
            raise busy()
        correct = await _login_cpu(verify_password, attempt.password, user.hash_password)
        # 改密、改名、轮换、过期或查询失败不能算作密码错误，也不能签发旧身份的会话。
        current = await lookup(name)
        issued_at = now()
        if (
            current != user or abs(issued_at - attempt.ts) > window
            or (rotate and (user.k_prev_until is None or issued_at > user.k_prev_until))
        ):
            raise HTTPException(status_code=401, detail="login failed")
        if not correct:
            # 未启用或损坏的凭据不算输错密码。沿用原验证器对旧版可用凭据的兼容性。
            if not re.fullmatch(r"[0-9a-fA-F]{32}\$[1-9]\d*\$[0-9a-fA-F]{64}", user.hash_password):
                raise HTTPException(status_code=401, detail="login failed")
            # 相同错误包只计算一次。不同的密码即便复用 nonce 也不能绕过计数。
            if not rejected.check_and_add(name, attempt.request_hash, issued_at, 2 * window):
                raise busy()
            limit.failed_password(name)
            raise HTTPException(status_code=401, detail="login failed")
        # 同账号从准入到此处互斥。有效 nonce 不能提前驱逐，2W 覆盖客户端时钟超前的情况。
        if not nonce_cache.check_and_add(name, attempt.client_nonce, issued_at, 2 * window):
            raise busy()
        limit.succeeded(name)
        session_id, session = session_store.create(user.name, user.nickname, issued_at, uid=user.uid, confirmed=False)
        # 响应用**匹配到的** K_user 加密(0066:旧钥登录须旧钥封响应,否则客户端解不开):
        # session_token 只在此加密下发一次、绝不明文上线(auth.md 铁律);rotate=true = 在用旧钥、尽快换新。
        k_user = bytes.fromhex(matched_key)  # read_login 已验匹配键为合法 16B hex,此处安全
        payload = json.dumps(
            {
                "protocol": LOGIN_PROTOCOL,
                "role": "server",
                "route": LOGIN_ROUTE,
                "name": user.name,
                "client_nonce": attempt.client_nonce,
                "ts": attempt.ts,
                "request_hash": attempt.request_hash,
                "issued_at": issued_at,
                "max_skew_s": gameconfig.LOGIN_REPLAY_WINDOW_SECONDS,
                "confirm_by": session.confirm_by,
                "session_id": session_id,
                "session_token": session.token.hex(),
                **session.timing(),
                "rotate": rotate,
            }
        ).encode("utf-8")
        response = seal_envelope(*login_keys(k_user, response=True), 1, payload)
        return LoginResponse(frame=response.hex())

    return router
