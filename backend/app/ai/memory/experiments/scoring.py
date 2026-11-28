"""固定中文检查点共用的回答字段核对。"""

import re
import unicodedata
from collections.abc import Iterable

citation_mark = re.compile(r"\[([1-9][0-9]?)\]")
_field = re.compile(r"^[\s*>#·\-•|]*(?:\d+[.)、]\s*)?([^:：\n]{1,30})[:：]\s*(.+)$")
_prefix = re.compile(r"^[\s*>#·\-•|]*(?:\d+[.)、]\s*)?")
_label_decoration = re.compile(r"^[^\w]+")
_unit_value = re.compile(r"(\d+(?:\.\d+)?|[零〇一二三四五六七八九十百千万两]+)(?:元|人|册|天|分钟|小时)")
_current = re.compile(
    r"(?:以前|之前|原先|原来|原预算).+(?:，|,)\s*(?:现[在行]|目前|当前|最新|最终)(?:的)?"
    r"(?:预算)?\s*(?:已)?(?:调整为|改为|改成|是|为|[:：])?\s*(.+)$"
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s*_\x60'\"“”「」『』。！!，,；;|]+", "", text)


def value_text(text: str) -> str:
    body = citation_mark.sub("", text).strip()
    if updated := _current.search(body):
        body = updated.group(1)
    return normalize(re.split(r"[（(]", body, maxsplit=1)[0]).rstrip(".")


def aliases(values: list[str]) -> set[str]:
    normalized = {value_text(value) for value in values}
    # 检查点已在字段和问题中限定单位，允许答案只写数值。
    return normalized | {match[1] for value in normalized if (match := _unit_value.fullmatch(value))}


def _labels(label: str) -> tuple[str, ...]:
    key = normalize(label)
    return key, f"当前{key}", f"最新{key}", f"最终{key}", f"实际{key}"


def answer_fields(answer: str, expected: Iterable[str]) -> dict[str, list[str]]:
    known = {name for label in expected for name in _labels(label)}
    labels: dict[str, list[str]] = {}
    pending = None
    for line in re.split(r"[\n；;]", answer):
        line = line.strip()
        if not line:
            continue
        if match := _field.match(line):
            key, value = match.groups()
            labels.setdefault(normalize(_label_decoration.sub("", key)), []).append(value)
            pending = None
        elif (key := normalize(_label_decoration.sub("", _prefix.sub("", line))).rstrip(":：")) in known:
            pending = key
        elif pending is not None:
            labels.setdefault(pending, []).append(line)
            pending = None
    return labels


def values_for_field(labels: dict[str, list[str]], label: str, alternatives: Iterable[str] = ()) -> list[str]:
    keys = dict.fromkeys(name for item in (label, *alternatives) for name in _labels(item))
    return [value for key in keys for value in labels.get(key, [])]


def score_demo(answer: str, expected: list[dict]) -> dict:
    labels = answer_fields(answer, (name for item in expected for name in (item["key"], *item.get("key_aliases", ()))))
    results = []
    for item in expected:
        accepted = aliases(item["accept"])
        rejected = aliases(item.get("reject", []))
        actual = [value_text(value) for value in values_for_field(labels, item["key"], item.get("key_aliases", ()))]
        passed = bool(actual) and all(value in accepted and value not in rejected for value in actual)
        results.append({"field": item["key"], "expected": item["accept"], "passed": passed})
    return {"status": "pass" if results and all(item["passed"] for item in results) else "fail", "items": results}
