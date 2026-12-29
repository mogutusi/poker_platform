"""先验登录信封和受保护的账号、方向与协议，再核对密码。失败不记录凭据或载荷。"""

import json
import math
import re
from dataclasses import dataclass, field

from ttxsgm import KDF_sm3, sm3_hash_bytes

from app.auth.channel import FrameError, open_envelope
from app.auth.passwords import verify_password

LOGIN_PROTOCOL = "login-v1"
LOGIN_ROUTE = "POST /user/login"
LOGIN_MAX_BYTES = 65536


def login_keys(k_user: bytes, *, response: bool) -> tuple[bytes, bytes]:
    """沿用现有信封的派生接口，为请求和应答分配各自的域。"""
    if len(k_user) != 16:
        raise ValueError("invalid login key")
    enc, mac = (b"\x07", b"\x08") if response else (b"\x05", b"\x06")
    return KDF_sm3(k_user + enc, 16), KDF_sm3(k_user + mac, 32)


@dataclass
class LoginProof:
    # authenticate 成功产出:密码已验通过。client_nonce/ts 供端点做登录包重放防护(freshness + nonce 去重,见 changes/0063)。
    client_nonce: str
    ts: float  # 客户端封 信封 时的墙钟(epoch 秒);端点验 |now-ts| ≤ LOGIN_REPLAY_WINDOW_SECONDS(防旧包重放)


@dataclass
class LoginAttempt:
    """仅证明请求来自持有 K_user 的客户端。只有核对密码后才允许创建会话。"""
    client_nonce: str
    ts: float
    password: str = field(repr=False)
    request_hash: str = field(repr=False)


def read_login(k_user_hex: str | None, name: str, frame: bytes) -> LoginAttempt | None:
    if k_user_hex is None:
        return None  # 该用户未启用登录(NULL 鉴权列)
    try:
        keys = login_keys(bytes.fromhex(k_user_hex), response=False)
        seq, plaintext = open_envelope(*keys, frame, LOGIN_MAX_BYTES)
        payload = json.loads(plaintext)
        if (
            seq != 1 or payload["protocol"] != LOGIN_PROTOCOL or payload["role"] != "client"
            or payload["route"] != LOGIN_ROUTE or payload["name"] != name
        ):
            return None
        password = payload["password"]
        client_nonce = payload["client_nonce"]
        ts = payload["ts"]
    except (FrameError, ValueError, KeyError, TypeError, RecursionError):
        return None  # 解密坏 / JSON 坏 / 缺字段 / payload 非 dict → 一律不放行
    if not isinstance(password, str) or not password or not isinstance(client_nonce, str):
        return None  # 字段类型不符 → 拒
    if re.search(r"[\ud800-\udfff]", password):
        return None  # 非法 Unicode 不属于真实密码校验失败
    if not re.fullmatch(r"[0-9a-f]{32}", client_nonce):
        return None
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None  # bool 是 int 子类,显式拒;非数值拒
    try:
        ts_f = float(ts)  # 一次转换兼挡两坑:巨整数 int(json 解析 400 位字面量)→ OverflowError
    except OverflowError:
        # 巨整数 ts 若逃出本函数会冒成端点 500(login.py 对 authenticate 无 try),既破 fail-closed
        # 铁律,又让「500 vs 401」成为 K_user 猜测正确性的预言机(错钥在 json 解析即败回 401)。
        return None
    if not math.isfinite(ts_f):
        return None  # 须为**有限**数值:json 会解析非标 NaN/Infinity,而 NaN 与任何数比较恒 False
        # → |now-ts| > 窗 永不成立 → freshness 守卫形同虚设,故 fail-closed 拒
    return LoginAttempt(client_nonce, ts_f, password, sm3_hash_bytes(frame).hex())


def authenticate(
    hash_password: str | None, k_user_hex: str | None, name: str, frame: bytes
) -> LoginProof | None:
    """无状态校验入口。登录路由在两步之间另做重放和时效检查。"""
    attempt = read_login(k_user_hex, name, frame)
    if hash_password is None or attempt is None or not verify_password(attempt.password, hash_password):
        return None
    return LoginProof(client_nonce=attempt.client_nonce, ts=attempt.ts)
