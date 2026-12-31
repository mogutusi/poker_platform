"""可选启动器握手。Go 仅处理通过账号认证的 open，密码验证和会话管理留在原服务。"""
import asyncio
import hmac
import json
import re
import subprocess
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from app import gameconfig
from app.auth.channel import FrameError, hmac_sm3, open_envelope
from app.auth.credentials import LOGIN_MAX_BYTES
from app.auth.nonce import NonceCache
from app.db.queries import LoginUser
from app.rest.login_limit import busy

_TTL = 90
_CAPACITY = 256
_MAX_UPDATE = 4 * 1024 * 1024


def denied() -> HTTPException:
    return HTTPException(status_code=401, detail="login failed")


def _hex(s: object, size: int) -> bool:
    return isinstance(s, str) and len(s) == size and re.fullmatch(r"[0-9a-f]+", s) is not None


def _frame(s: object, maximum: int) -> bool:
    return isinstance(s, str) and 128 <= len(s) <= maximum * 2 and len(s) % 32 == 0 and _hex(s, len(s))


class OpenRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str
    nonce: str
    ts: int
    point: str
    mac: str

    def check(self, now: float) -> None:
        if not (
            1 <= len(self.name) <= 15 and not re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", self.name)
            and _hex(self.nonce, 32) and 0 < self.ts < 2**63
            and abs(self.ts - now) <= gameconfig.LOGIN_REPLAY_WINDOW_SECONDS
            and _hex(self.point, 130) and self.point.startswith("04") and _hex(self.mac, 64)
        ):
            raise denied()

    def authenticate(self, user: LoginUser | None, now: float) -> tuple[str, bool]:
        if not user or not user.hash_password or not user.k_cur or user.name != self.name:
            raise denied()
        message = f"poker/open/v1\n{self.name}\n{self.nonce}\n{self.ts}\n{self.point}".encode()
        for key, rotate in ((user.k_cur, False), (user.k_prev, True)):
            if rotate and (user.k_prev_until is None or now > user.k_prev_until):
                continue
            if not key or not re.fullmatch("[0-9a-fA-F]{32}", key):
                continue
            if not gameconfig.DEV_SEED_USERS and key.lower() == gameconfig.DEMO_KUSER:
                continue
            if hmac.compare_digest(hmac_sm3(bytes.fromhex(key), message).hex(), self.mac):
                return key, rotate
        raise denied()


def exchange(helper: str, req: OpenRequest, key: str) -> tuple[bytes, dict]:
    # 只走受信任的本机可执行文件。密钥仅通过 stdin 传递，不将 stderr 或失败内容交给日志。
    try:
        proc = subprocess.run(
            [helper], input=json.dumps({**req.model_dump(), "key": key}).encode(),
            capture_output=True, check=True, timeout=5,
        )
        result = json.loads(proc.stdout)
        reply = result["reply"]
        if not (
            _hex(result["boot"], 64) and _hex(result["boot_id"], 32)
            and isinstance(reply, dict) and set(reply) == {"boot_id", "point", "signature", "frame"}
            and reply["boot_id"] == result["boot_id"] and _hex(reply["point"], 130)
            and reply["point"].startswith("04") and _frame(reply["frame"], _MAX_UPDATE)
            and isinstance(reply["signature"], str) and 16 <= len(reply["signature"]) <= 144
            and len(reply["signature"]) % 2 == 0 and _hex(reply["signature"], len(reply["signature"]))
        ):
            raise ValueError("invalid helper response")
        return bytes.fromhex(result["boot"]), reply
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, RecursionError):
        raise HTTPException(status_code=503, detail="bootstrap unavailable") from None


class BootLogin(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    boot_id: str
    frame: str

    def password(self, boot: bytes) -> str:
        try:
            seq, raw = open_envelope(*login_keys(boot, response=False), bytes.fromhex(self.frame), LOGIN_MAX_BYTES)
            body = json.loads(raw)
            if seq != 1 or not isinstance(body, dict) or set(body) != {"boot_id", "password"}:
                raise denied()
            password = body["password"]
            if body["boot_id"] != self.boot_id or not isinstance(password, str) or not password:
                raise denied()
            if re.search(r"[\ud800-\udfff]", password):
                raise denied()
            return password
        except (FrameError, ValueError, RecursionError):
            raise denied() from None


def login_keys(boot: bytes, *, response: bool) -> tuple[bytes, bytes]:
    label = b"login/response/" if response else b"login/request/"
    return hmac_sm3(boot, label + b"enc")[:16], hmac_sm3(boot, label + b"mac")


@dataclass(slots=True, repr=False)
class Pending:
    boot: bytes
    user: LoginUser
    rotate: bool
    expires: float
    timer: asyncio.TimerHandle = field(init=False)


class BootStore:
    """单事件循环中维护，等待期间也按时释放敏感状态，绝不挤掉尚未过期的握手。"""

    def __init__(self):
        self.pending: dict[str, Pending] = {}
        self.nonces = NonceCache()

    def reserve(self, req: OpenRequest, now: float) -> None:
        if self.nonces.contains(req.name, req.nonce, now):
            raise denied()
        if len(self.pending) >= _CAPACITY or not self.nonces.check_and_add(
            req.name, req.nonce, now, 2 * gameconfig.LOGIN_REPLAY_WINDOW_SECONDS,
        ):
            raise busy()

    def put(self, ident: str, secret: bytes, user: LoginUser, rotate: bool, now: float) -> None:
        if ident in self.pending or len(self.pending) >= _CAPACITY:
            raise busy()
        record = Pending(secret, user, rotate, now + _TTL)
        record.timer = asyncio.get_running_loop().call_later(_TTL, self.pending.pop, ident, None)
        self.pending[ident] = record

    def get(self, req: BootLogin, now: float) -> Pending:
        if not _hex(req.boot_id, 32) or not _frame(req.frame, LOGIN_MAX_BYTES):
            raise denied()
        record = self.pending.get(req.boot_id)
        if not record or now >= record.expires:
            raise denied()
        return record

    def consume(self, ident: str, record: Pending, now: float) -> None:
        if self.pending.get(ident) is not record or now >= record.expires:
            raise denied()
        self.pending.pop(ident)
        record.timer.cancel()
