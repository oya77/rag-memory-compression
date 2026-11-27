"""日志初始化。控制台输出，不记录请求正文和凭据。"""

from loguru import logger

_configured = False


def setup_logging() -> None:
    """生命周期：启动。重复调用直接返回。"""
    global _configured
    if _configured:
        return
    logger.remove()
    logger.add(
        lambda message: print(message, end=""),
        level="INFO",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}",
        diagnose=False,
        backtrace=False,
    )
    _configured = True


def get_logger(channel: str):
    """按通道取日志器。业务日志只写调用方传入的字段。"""
    return logger.bind(channel=channel)
