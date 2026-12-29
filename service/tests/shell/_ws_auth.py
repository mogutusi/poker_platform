"""模拟客户端持钥握手。业务收发仍由用例负责。"""

from ttxsgm import KDF_sm3

from app.auth.channel import hmac_sm3
from app.auth.session import Session
from tests.shell._fakes import FakeWS


def make_proof(session: Session, sid: str, challenge: bytes) -> tuple[bytes, bytes]:
    nonce = bytes(range(64, 80))
    transcript = sid.encode("ascii") + b"\0" + challenge + nonce
    key = KDF_sm3(session.token + b"\x09", 32)
    proof = nonce + hmac_sm3(key, b"poker/ws/v1/client\0" + transcript)
    return proof, hmac_sm3(key, b"poker/ws/v1/server\0" + transcript)


class ProvingWS(FakeWS):
    def __init__(self, sid: str, session: Session):
        super().__init__()
        self.sid = sid
        self.session = session
        self.expected_ready = None

    async def send_bytes(self, data: bytes) -> None:
        await super().send_bytes(data)
        if len(self.sent_bytes) == 1:
            proof, self.expected_ready = make_proof(self.session, self.sid, data)
            self.feed_bytes(proof)
