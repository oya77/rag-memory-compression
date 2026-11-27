"""把各类异常收成同一种错误响应。堆栈只记一次，不返回给调用方。"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions.errors import BusinessError
from app.core.logging import get_logger

logger = get_logger("common")


def _body(code: int, message: str) -> dict:
    return {"code": code, "message": message, "data": None, "meta": None}


def register_exception_handlers(app: FastAPI) -> None:
    """启动时注册一次。"""

    @app.exception_handler(BusinessError)
    async def handle_business(request: Request, exc: BusinessError) -> JSONResponse:
        logger.warning("业务拒绝 {} {} {}", request.method, request.url.path, exc.status_code)
        return JSONResponse(
            status_code=exc.status_code,
            content=_body(exc.status_code, exc.detail),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        logger.warning("参数不合法 {} {}", request.method, request.url.path)
        return JSONResponse(status_code=422, content=_body(422, "参数不合法"))

    @app.exception_handler(IntegrityError)
    async def handle_integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("数据冲突 {} {}", request.method, request.url.path)
        return JSONResponse(status_code=409, content=_body(409, "数据冲突"))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return JSONResponse(status_code=exc.status_code, content=_body(exc.status_code, message))

    @app.exception_handler(Exception)
    async def handle_unknown(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        logger.bind(request_id=request_id).opt(exception=exc).error(
            "未知服务错误 {} {}", request.method, request.url.path,
        )
        return JSONResponse(
            status_code=500,
            content=_body(500, "服务暂时不可用"),
            headers={"X-Request-ID": request_id} if request_id else None,
        )
