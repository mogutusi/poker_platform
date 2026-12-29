"""REST 加密信封的测试脚手架(0094 抽出)。

信封收编三个读端点之后,「封请求 / 拆响应」这套 10 行在 6 个测试文件里各抄一份就太多了——
而它直接压在协议面上(密钥分域、seq 回显、内层 JSON 形状),抄一份就多一处会漏改的地方。
测试不装 httpx/TestClient,一律取 `APIRoute.endpoint` 直接 await(见各文件的 `_endpoint`)。
"""

import json

from app.auth.channel import derive_rest_keys, open_envelope, seal_envelope
from app.auth.session import Session
from app.rest.secure import SecureRequest, SecureResponse

T0 = 1_000_000.0  # 固定「现在」;会话过期与否由测试自己控
TTL = 3600
MAX_FRAME = 65536


def seal_req(path: str, sid: str, session: Session, seq: int, params: dict, *, keys=derive_rest_keys) -> SecureRequest:
    enc, mac = keys(session.token)
    body = {"protocol": "rest-v1", "role": "client", "sid": sid, "route": f"POST {path}", "data": params}
    frame = seal_envelope(enc, mac, seq, json.dumps(body).encode())
    return SecureRequest(sid=sid, frame=frame.hex())


def open_resp(path: str, sid: str, session: Session, resp: SecureResponse, *, max_frame: int = MAX_FRAME) -> tuple[int, dict]:
    enc, mac = derive_rest_keys(session.token)
    seq, plaintext = open_envelope(enc, mac, bytes.fromhex(resp.frame), max_frame)
    body = json.loads(plaintext)
    assert body["protocol"] == "rest-v1" and body["role"] == "server"
    assert body["sid"] == sid and body["route"] == f"POST {path}"
    return seq, body["data"]


async def call(path: str, endpoint, sid: str, session: Session, params: dict, seq: int = 1) -> dict:
    resp = await endpoint(seal_req(path, sid, session, seq, params))
    echoed, payload = open_resp(path, sid, session, resp)
    assert echoed == seq
    return payload
