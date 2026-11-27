"""按通道和日期写入文本日志，常规通道的错误单独归档。"""

import logging
import re
import sys
from datetime import timedelta, timezone
from threading import Lock
from traceback import extract_tb

from loguru import logger

from app.core import config
from app.core.logging.context import request_context
from app.core.logging.redaction import redact

_configured = False
_lock = Lock()
_china = timezone(timedelta(hours=8))
_channel = re.compile(r"[a-z0-9_-]{1,64}")
_secret_names = ("DASHSCOPE_API_KEY", "OPENAI_API_KEY", "QDRANT_API_KEY")


def _single_line(value: object) -> str:
    return str(value).replace("\r", "\\r").replace("\n", "\\n")


def _write_record(message, console_level: int) -> None:
    record = message.record
    extra = record["extra"]
    now = record["time"].astimezone(_china)
    channel = str(extra.get("channel") or "common").lower()
    if not _channel.fullmatch(channel):
        channel = "common"
    secrets = tuple(secret for name in _secret_names if (secret := (config.get(name) or "").strip()))
    level = record["level"]
    source = extra.get("source") or f"{record['file'].name}:{record['line']}"
    body = _single_line(redact(record["message"], secrets))
    request_id = extra.get("request_id") or request_context.get().get("request_id")
    if request_id:
        body += f" request_id={_single_line(redact(request_id, secrets))}"
    details = redact(extra.get("details"), secrets)
    if isinstance(details, dict):
        body += "".join(f" {_single_line(key)}={_single_line(value)}" for key, value in details.items())
    elif details:
        body += f" details={_single_line(details)}"
    line = f"{now:%Y-%m-%d %H:%M:%S} | {level.name:<8} | {channel} | {source} | {body}"
    text = line + "\n"
    if (exception := record["exception"]) and exception.type is not None:
        text += "Traceback (most recent call last):\n"
        for frame in extract_tb(exception.traceback):
            filename = _single_line(redact(frame.filename, secrets))
            text += f'  File "{filename}", line {frame.lineno}, in {frame.name}\n'
        text += f"{exception.type.__name__}\n"
    if level.no >= logging.DEBUG:
        name = "error.log" if level.no >= logging.ERROR and channel != "ai" else f"{now:%Y年%m月%d日}.log"
        directory = config.log_dir() / channel
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / name).open("a", encoding="utf-8") as target:
                target.write(text)
        except OSError as exc:
            print(f"日志落盘失败：{type(exc).__name__}", file=sys.stderr, flush=True)
    if level.no >= console_level:
        print(line, flush=True)


class _ServerHandler(logging.Handler):
    """将 Uvicorn 服务日志纳入同一套输出。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        source = f"{record.filename}:{record.lineno}"
        get_logger("common").bind(source=source).opt(exception=record.exc_info).log(level, record.getMessage())


def setup_logging() -> None:
    """生命周期：启动。重复调用直接返回。"""
    global _configured
    with _lock:
        if _configured:
            return
        console_level = logger.level((config.get("LOG_LEVEL") or "INFO").upper()).no
        logger.remove()
        logger.add(
            lambda message: _write_record(message, console_level),
            level=0,
            format=lambda record: "{message}",
            diagnose=False,
            backtrace=False,
            catch=False,
        )
        server = logging.getLogger("uvicorn")
        server.handlers = [_ServerHandler()]
        server.propagate = False
        for name in ("uvicorn.error", "uvicorn.asgi"):
            child = logging.getLogger(name)
            child.handlers = []
            child.propagate = True
        access = logging.getLogger("uvicorn.access")
        access.handlers = []
        access.propagate = False
        _configured = True


def get_logger(channel: str = "common"):
    """按通道取日志器。业务日志只写调用方传入的字段。"""
    return logger.bind(channel=channel)
