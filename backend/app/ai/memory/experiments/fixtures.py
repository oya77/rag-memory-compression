"""从冻结评测读取蓝杉更正后的相同历史前缀。"""

import json
from functools import lru_cache

from app.ai.memory.short_term.history import HistoryMessage
from app.core import config
from app.core.exceptions.errors import BusinessError

fixture_id = "golden-v1:budget_changes:corrected"


@lru_cache(maxsize=1)
def demo_snapshot() -> tuple[tuple[HistoryMessage, ...], str, list[dict]]:
    path = config.root / "data" / "datasets" / "golden.json"
    try:
        fixture = json.loads(path.read_text(encoding="utf-8"))
        if fixture["version"] != 1:
            raise ValueError("黄金集不是 v1")
        sample = next(case for case in fixture["cases"] if case["id"] == "budget_changes")
        # 对齐黄金集 v1 的固定扩展规则，不引入评测脚本作为运行时依赖。
        padding = "\n".join([fixture["padding_text"]] * 7)
        messages = []
        for item in sample["turns"]:
            if item.get("check", {}).get("id") == "corrected":
                return tuple(messages), item["user"], item["check"]["values"]
            if rounds := item.get("padding"):
                for _ in range(rounds):
                    index = len(messages) // 2 + 1
                    question = f"校对练习第 {index} 篇。请仅回复「已校对」，不用总结。\n\n{padding}"
                    messages.extend(_turn(len(messages), question, "已校对。"))
            else:
                messages.extend(_turn(len(messages), item["user"], item["assistant"]))
        raise ValueError("找不到蓝杉更正检查点")
    except (OSError, KeyError, StopIteration, TypeError, ValueError) as exc:
        raise BusinessError(503, "固定实验样例暂不可用") from exc


def _turn(length: int, user: str, assistant: str) -> tuple[HistoryMessage, HistoryMessage]:
    return (HistoryMessage(length + 1, "user", user), HistoryMessage(length + 2, "assistant", assistant))
