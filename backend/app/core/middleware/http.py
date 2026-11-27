"""在 ASGI 请求结束时记录访问概要和传输字节数。"""

from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger
from app.core.logging.context import request_context

logger = get_logger("http")


class HttpAccessLogMiddleware:
    """为每个 HTTP 请求关联日志编号，保持 ASGI 事件顺序。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_context.set({"request_id": request_id})
        started = perf_counter()
        status = 500
        request_bytes = response_bytes = 0
        disconnected = False
        error_type = None

        async def count_request() -> Message:
            nonlocal request_bytes, disconnected
            message = await receive()
            if message["type"] == "http.request":
                request_bytes += len(message.get("body", b""))
            elif message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def send_response(message: Message) -> None:
            nonlocal status, response_bytes
            if message["type"] == "http.response.start":
                message = {**message, "headers": message.get("headers", ())}
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body", b""))

        try:
            await self.app(scope, count_request, send_response)
        except BaseException as exc:
            error_type = type(exc).__name__
            raise
        finally:
            try:
                method, path = scope["method"], scope["path"]
                duration_ms = round((perf_counter() - started) * 1000, 2)
                details = {
                    "request_bytes": request_bytes,
                    "response_bytes": response_bytes,
                }
                if disconnected:
                    details["disconnected"] = True
                if error_type is not None:
                    details["error_type"] = error_type
                logger.bind(details=details).info(
                    "{} {} {} {:.2f}ms", method, path, status, duration_ms,
                )
            finally:
                request_context.reset(token)
