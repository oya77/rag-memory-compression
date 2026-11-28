"""从读者服务数据读取压缩实验的同一段对话原文。"""

import json
from functools import lru_cache

from app.ai.memory.short_term.history import HistoryMessage
from app.core import config
from app.core.exceptions.errors import BusinessError

fixture_path = config.root / "data" / "datasets" / "上海图书馆读者服务" / "golden.json"
fixture_id = "shanghai-library-v2:research_visit:corrected"


@lru_cache(maxsize=1)
def demo_snapshot() -> tuple[tuple[HistoryMessage, ...], str, list[dict]]:
    try:
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        if fixture["version"] != 2:
            raise ValueError("读者服务数据版本不匹配")
        sample = next(case for case in fixture["cases"] if case["id"] == fixture["demo_case"])
        messages = []
        for item in sample["turns"]:
            if (item.get("check") or {}).get("id") == fixture["demo_check"]:
                return tuple(messages), item["user"], item["check"]["values"]
            messages.extend(_turn(len(messages), item["user"], item["assistant"]))
        raise ValueError("找不到走访安排检查点")
    except (OSError, KeyError, StopIteration, TypeError, ValueError) as exc:
        raise BusinessError(503, "固定实验样例暂不可用") from exc


def _turn(length: int, user: str, assistant: str) -> tuple[HistoryMessage, HistoryMessage]:
    return (HistoryMessage(length + 1, "user", user), HistoryMessage(length + 2, "assistant", assistant))
