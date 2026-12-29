"""WS 建连持钥证明。握手独立于游戏帧信道，不读取或写入会话帧序号。"""

import hmac
import secrets

from ttxsgm import KDF_sm3

from app.auth.channel import hmac_sm3

_CHALLENGE_SIZE = 32
_CLIENT_NONCE_SIZE = 16
_TAG_SIZE = 32


def new_challenge() -> bytes:
    return secrets.token_bytes(_CHALLENGE_SIZE)


def verify_proof(token: bytes, sid: str, challenge: bytes, proof: bytes) -> bytes | None:
    """一次连接一个挑战。验证客户端响应，成功时返回绑定本次握手的服务端确认。"""
    if len(challenge) != _CHALLENGE_SIZE or len(proof) != _CLIENT_NONCE_SIZE + _TAG_SIZE:
        return None
    key = KDF_sm3(token + b"\x09", _TAG_SIZE)
    transcript = sid.encode("ascii") + b"\0" + challenge + proof[:_CLIENT_NONCE_SIZE]
    expected = hmac_sm3(key, b"poker/ws/v1/client\0" + transcript)
    if not hmac.compare_digest(proof[_CLIENT_NONCE_SIZE:], expected):
        return None
    return hmac_sm3(key, b"poker/ws/v1/server\0" + transcript)
