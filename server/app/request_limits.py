"""Bound request body buffering before FastAPI parses JSON."""
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

MAX_BODY_BYTES = 256 * 1024


class RequestBodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return

        for key, value in scope["headers"]:
            if key == b"content-length":
                if not value.isdigit() or len(value) > 20:
                    await JSONResponse({"code": "INVALID_LENGTH", "message": "Invalid input"}, 400)(scope, receive, send)
                    return
                if int(value) > MAX_BODY_BYTES:
                    await self.reject(scope, receive, send)
                    return
        buffer = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(buffer) + len(chunk) > MAX_BODY_BYTES:
                await self.reject(scope, receive, send)
                return
            buffer.extend(chunk)
            if not message.get("more_body", False):
                break

        body = bytes(buffer)

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            result, body = body, None
            return {"type": "http.request", "body": result, "more_body": False}

        await self.app(scope, replay, send)

    @staticmethod
    async def reject(scope: Scope, receive: Receive, send: Send) -> None:
        await JSONResponse({"code": "BODY_TOO_LARGE", "message": "Request body exceeds the limit"},
                           413)(scope, receive, send)
