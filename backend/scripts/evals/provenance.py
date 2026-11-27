"""核对蓝杉验收场景的摘要要点与已保存原话。"""

import re

from .scoring import normalize

answer_checks = ("initial", "corrected", "name_after_restart")
reload_check = "resumed"
_original_code = "周末活动代号是蓝杉，预算 300 元。请简短确认。"
_original_correction = "更正：预算调成 180 元，代号不变。"
_memory_fields = ("summary", "summary_items", "covered_message_id", "compressions")


def original_view(message: dict) -> dict:
    return {key: message[key] for key in ("id", "role", "content")}


def memory_view(memory: dict | None) -> dict | None:
    return {key: memory.get(key) for key in _memory_fields} if memory is not None else None


def _matches(item: dict, field: str, values: tuple[str, ...]) -> bool:
    text = normalize(item.get("text") or "")
    return field in text and any(
        re.search(rf"(?<!\d){re.escape(value)}", text) if value[0].isdigit() else value in text
        for value in values
    )


def _source_check(memory: dict, by_id: dict[int, dict], field: str, values: tuple[str, ...], original: str) -> dict:
    covered = memory.get("covered_message_id")
    source = next((message for message in by_id.values()
                   if message["role"] == "user" and message["content"].strip() == original), None)
    matching = [item for item in memory.get("summary_items") or [] if _matches(item, field, values)]
    result = {"field": field, "expected_original": original, "expected_source": source,
              "matching_items": matching, "linked_sources": []}
    if source is None:
        return {**result, "status": "failed", "reason": "original_missing"}
    if covered is None or source["id"] > covered:
        return {**result, "status": "pending", "reason": "source_not_covered"}
    if not matching:
        return {**result, "status": "failed", "reason": "summary_item_missing"}

    references = [item.get("source_message_ids") or [] for item in matching]
    if any(not isinstance(ids, list) or any(type(key) is not int or key <= 0 for key in ids) for ids in references):
        return {**result, "status": "failed", "reason": "invalid_reference"}
    keys = sorted({key for ids in references for key in ids})
    result["linked_sources"] = [by_id[key] for key in keys if key in by_id]
    unmatched = [key for key in keys if key not in by_id]
    if unmatched:
        return {**result, "status": "failed", "reason": "source_outside_conversation", "unmatched_ids": unmatched}
    if keys and keys[-1] > covered:
        return {**result, "status": "failed", "reason": "reference_not_covered"}
    if any(not ids for ids in references):
        return {**result, "status": "failed", "reason": "missing_reference"}
    if any(source["id"] not in ids for ids in references):
        return {**result, "status": "failed", "reason": "wrong_reference"}
    return {**result, "status": "passed"}


def audit_answer(check: str, memory: dict | None, originals: list[dict], *, context_status: str | None = None) -> dict:
    report = {"phase": check, "covered_message_id": (memory or {}).get("covered_message_id"),
              "compressions": (memory or {}).get("compressions"), "checks": []}
    if context_status == "fallback":
        return {**report, "status": "failed", "reason": "compression_fallback"}
    if memory is None:
        return {**report, "status": "pending", "reason": "memory_missing"}
    by_id = {message["id"]: original_view(message) for message in originals}
    checks = [_source_check(memory, by_id, "代号", ("蓝杉",), _original_code)]
    if check == "corrected":
        checks.append(_source_check(memory, by_id, "预算", ("180元", "一百八十元"), _original_correction))
        obsolete = [item for item in memory.get("summary_items") or []
                    if _matches(item, "预算", ("300元", "三百元"))]
        checks.append({"field": "已失效的预算", "status": "failed" if obsolete else "passed",
                       "reason": "obsolete_item" if obsolete else None, "matching_items": obsolete})
    statuses = {result["status"] for result in checks}
    status = "failed" if "failed" in statuses else "pending" if "pending" in statuses else "passed"
    return {**report, "status": status, "checks": checks}


def audit_reload(before: dict | None, after: dict | None, originals: list[dict], reloaded: list[dict]) -> dict:
    expected = [original_view(message) for message in originals]
    actual = [original_view(message) for message in reloaded]
    before, after = memory_view(before), memory_view(after)
    result = {"phase": reload_check, "original_count": len(expected), "reloaded_count": len(actual),
              "before_memory": before, "reloaded_memory": after}
    if actual != expected:
        missing = [message["id"] for message in expected if message not in actual]
        return {**result, "status": "failed", "reason": "originals_changed", "missing_or_changed_ids": missing}
    if before is None or after is None:
        return {**result, "status": "pending", "reason": "memory_missing"}
    if after != before:
        return {**result, "status": "failed", "reason": "memory_changed"}
    if (after["compressions"] or 0) < 2:
        return {**result, "status": "pending", "reason": "insufficient_compressions"}
    return {**result, "status": "passed"}
