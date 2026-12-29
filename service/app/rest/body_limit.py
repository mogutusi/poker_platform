"""在 JSON 解析、Pydantic 和解密之前限制请求体，兼容分块传输。"""
import asyncio

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import gameconfig


class BodyLimit:
    def __init__(self, app: ASGIApp, limit: int | None = None):
        self.app = app
        self.limit = limit or 2 * gameconfig.REST_FRAME_MAX_BYTES + gameconfig.HTTP_BODY_HEADER_BYTES
        self.upload_limit = limit or 2 * gameconfig.config.media_upload_frame_bytes + gameconfig.HTTP_BODY_HEADER_BYTES
        self._uploads = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        # 限制尚未收到完整请求体的上传连接数。其余接口不受图片专用预算影响。
        if scope.get("path") != "/media/upload":
            return await self._post(scope, receive, send, self.limit)
        if self._uploads >= gameconfig.MEDIA_UPLOAD_CAPACITY:
            return await PlainTextResponse("media busy", 429)(scope, receive, send)
        self._uploads += 1
        try:
            await self._post(scope, receive, send, self.upload_limit)
        finally:
            self._uploads -= 1

    async def _post(self, scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        headers = dict(scope["headers"])
        if headers.get(b"content-encoding", b"identity").lower() != b"identity":
            return await PlainTextResponse("unsupported encoding", 415)(scope, receive, send)
        length = headers.get(b"content-length", b"0")
        if not length.isdigit() or len(length) > 10 or int(length) > limit:
            return await PlainTextResponse("request too large", 413)(scope, receive, send)
        body = bytearray()
        try:
            async with asyncio.timeout(gameconfig.HTTP_BODY_TIMEOUT_SECONDS):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > limit:
                        return await PlainTextResponse("request too large", 413)(scope, receive, send)
                    body.extend(chunk)
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            return await PlainTextResponse("request timed out", 408)(scope, receive, send)

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
