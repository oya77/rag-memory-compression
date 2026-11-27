"""将当前请求编号传给同一请求中的各个日志通道。"""

from contextvars import ContextVar

request_context: ContextVar[dict[str, str]] = ContextVar("request_context", default={})
