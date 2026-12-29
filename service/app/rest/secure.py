# REST 加密信封助手(P5,见 docs/auth.md §加密信道「REST」/ changes/0062)。需身份的 REST 端点共用:
# 请求 POST body {sid, frame=hex(iv‖ct‖mac)} → 查会话 → REST 域密钥(derive_rest_keys,与 ws 分域)→
# open_envelope(结构→MAC→解密→取 seq)→ 核对协议、方向、sid 和路由 → 滑动窗验序号 → 取 data。
# 响应 {frame},seq **回显请求 seq**(请求-响应绑定:重放旧响应答新请求必被客户端 seq 校验拒)。
# fail-closed:信封任何一步不过 → 统一 401(不泄败因,同 /user/login);信封验过后的失败由端点自定(500 等)。
# 脱敏红线(log.md):token/密钥/明文/密文不进日志,失败只记分类 reason。

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging

from anyio import CapacityLimiter, to_thread
from fastapi import HTTPException
from pydantic import BaseModel

from app import gameconfig
from app.auth.channel import FrameError, ReplayWindow, derive_rest_keys, open_envelope, seal_envelope
from app.auth.session import Session, SessionStore

log = logging.getLogger(__name__)
PROTOCOL = "rest-v1"


@dataclass(frozen=True, slots=True)
class RequestContext:
    sid: str
    route: str
    seq: int


class SecureRequest(BaseModel):
    sid: str  # 公开 selector(= session_id,登录下发);服务器据此查会话取密钥 + 身份
    frame: str  # hex(iv‖ct‖mac);内层明文 = seq(8B) ‖ 请求上下文和参数(REST 域密钥封,与 ws 帧分域)


class SecureResponse(BaseModel):
    frame: str  # hex(iv‖ct‖mac);内层明文 = 请求 seq‖ 响应上下文和数据


def _reject(reason: str) -> HTTPException:
    # 统一 401(fail-closed):不泄「sid 不识 / 过期 / MAC 坏 / 重放」之别;真因只落日志分类供定位。
    log.warning("secure request rejected reason=%s", reason)
    return HTTPException(status_code=401, detail="unauthorized")


def open_request(
    session_store: SessionStore, req: SecureRequest, now: float, path: str
) -> tuple[Session, RequestContext, dict]:
    # path 由服务端路由指定。先验证归属，再消耗序号和激活待确认会话。
    session = session_store.lookup(req.sid, now)
    if session is None:
        raise _reject("unknown_or_expired_sid")
    context, data = _decode(session.token, req, path, gameconfig.REST_FRAME_MAX_BYTES)
    return _accept(session, context, data)


async def open_media_upload(
    session_store: SessionStore, req: SecureRequest, now: Callable[[], float], limiter: CapacityLimiter
) -> tuple[Session, RequestContext, dict]:
    # 动图允许较大帧。令牌查找、防重放和会话确认都留在事件循环，大帧解封交给有界工作线程。
    session = session_store.lookup(req.sid, now())
    if session is None:
        raise _reject("unknown_or_expired_sid")
    path = "/media/upload"
    limit = gameconfig.config.media_upload_frame_bytes
    if len(req.frame) <= 2 * gameconfig.REST_FRAME_MAX_BYTES:
        context, data = _decode(session.token, req, path, limit)
    else:
        context, data = await to_thread.run_sync(_decode, session.token, req, path, limit, limiter=limiter)
        if session_store.lookup(req.sid, now()) is not session:
            raise _reject("unknown_or_expired_sid")
    return _accept(session, context, data)


def _decode(token: bytes, req: SecureRequest, path: str, limit: int) -> tuple[RequestContext, dict]:
    try:
        if len(req.frame) > 2 * limit:
            raise _reject("frame_too_large")
        frame = bytes.fromhex(req.frame)
    except ValueError:
        raise _reject("bad_frame_hex")
    enc_key, mac_key = derive_rest_keys(token)
    try:
        seq, plaintext = open_envelope(enc_key, mac_key, frame, limit)
    except FrameError as e:
        raise _reject(e.reason)
    try:
        body = json.loads(plaintext)
    except (ValueError, RecursionError):
        raise _reject("bad_payload_json")
    context = RequestContext(req.sid, f"POST {path}", seq)
    if not (
        isinstance(body, dict) and body.get("protocol") == PROTOCOL and body.get("role") == "client"
        and body.get("route") == context.route and body.get("sid") == context.sid
        and isinstance(body.get("data"), dict)
    ):
        raise _reject("bad_request_context")
    return context, body["data"]


def _accept(session: Session, context: RequestContext, data: dict) -> tuple[Session, RequestContext, dict]:
    if session.rest_window is None:  # 首个 REST 请求 lazy 建窗(同 ws 信道的 get-or-derive)
        session.rest_window = ReplayWindow(gameconfig.REST_REPLAY_WINDOW)
    if not session.rest_window.accept(context.seq):  # MAC 已验(真包)但 seq 重放/太旧 → 拒
        raise _reject("replayed_seq")
    session.confirmed = True
    return session, context, data


def seal_response(session: Session, context: RequestContext, payload: dict) -> SecureResponse:
    return seal_for_token(session.token, context, payload)


def seal_for_token(token: bytes, context: RequestContext, payload: dict) -> SecureResponse:
    # 大响应可在工作线程封装，只传入不可变令牌，会话和防重放状态保留在事件循环中。
    # 封响应:REST 域密钥 + 回显请求 seq(客户端验 MAC → 解密 → seq == 我发的,绑定请求-响应)。
    enc_key, mac_key = derive_rest_keys(token)
    body = {"protocol": PROTOCOL, "role": "server", "route": context.route, "sid": context.sid, "data": payload}
    frame = seal_envelope(enc_key, mac_key, context.seq, json.dumps(body).encode("utf-8"))
    return SecureResponse(frame=frame.hex())
