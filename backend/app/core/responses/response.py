"""统一响应信封：code、message、data、meta。"""

from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def ok(data: Any = None, message: str = "ok", code: int = 200) -> JSONResponse:
    """普通成功响应。"""
    return JSONResponse(
        status_code=code,
        content=jsonable_encoder(
            {"code": code, "message": message, "data": data, "meta": None}
        ),
    )


def created(data: Any = None, message: str = "ok") -> JSONResponse:
    """创建成功。"""
    return ok(data=data, message=message, code=201)
