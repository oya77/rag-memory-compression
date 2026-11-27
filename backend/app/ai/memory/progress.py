"""为会话历史各阶段记录同一套实时和持久化快照。"""

from collections.abc import Callable
from time import perf_counter

Progress = Callable[[str, str, dict], None]


def report(progress: Progress | None, step: str, status: str, *, started: float | None = None, **data) -> None:
    if progress is None:
        return
    if started is not None:
        data["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
    progress(step, status, data)


def begin(progress: Progress | None, step: str, **data) -> float:
    started = perf_counter()
    report(progress, step, "running", **data)
    return started
