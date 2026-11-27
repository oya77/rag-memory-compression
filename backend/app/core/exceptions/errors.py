"""业务异常：状态码加一句给人看的说明。"""


class BusinessError(Exception):
    """失败出口。detail 必须是字符串。"""

    def __init__(
        self, status_code: int, detail: str, headers: dict[str, str] | None = None
    ) -> None:
        if not isinstance(detail, str):
            raise TypeError("业务错误 detail 必须是字符串")
        self.status_code = status_code
        self.detail = detail
        self.headers = headers
        super().__init__(detail)
