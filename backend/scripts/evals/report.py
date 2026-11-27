"""汇总逐轮结果，区分质量、服务失败和未知用量。"""

from collections import defaultdict
from math import ceil

llm_fields = ("summary_usage", "route_usage", "answer_usage")


def _percentile(values: list[float], point: float) -> float | None:
    return sorted(values)[max(0, ceil(len(values) * point) - 1)] if values else None


def _latency(records: list[dict], key: str) -> dict:
    values = [record[key] for record in records if record.get(key) is not None and record["status"] == "done"]
    return {"count": len(values), "p50_ms": _percentile(values, 0.5), "p95_ms": _percentile(values, 0.95)}


def _usage(records: list[dict]) -> dict:
    result = {}
    for stage in llm_fields:
        values = [item for record in records if (item := record.get(stage)) is not None]
        result[stage] = {}
        for key in ("input_tokens", "output_tokens"):
            known = [number for item in values if (number := item.get(key)) is not None]
            result[stage][key] = {"known_sum": sum(known), "unknown_turns": len(values) - len(known)}
    for key in ("input_tokens", "output_tokens"):
        total = sum(result[stage][key]["known_sum"] for stage in llm_fields)
        unknown = sum(result[stage][key]["unknown_turns"] for stage in llm_fields)
        result[key] = {"known_sum": total, "unknown_stage_turns": unknown, "total": total if not unknown else None}
    result["embedding_input_tokens_estimate"] = sum(record.get("embedding_input_tokens_estimate") or 0 for record in records)
    return result


def _quality(records: list[dict], field: str) -> dict:
    passed = sum(bool(record.get("score", {}).get(field)) for record in records)
    return {"passed": passed, "count": len(records), "rate": passed / len(records) if records else None}


def aggregate(records: list[dict], strategies: list[str], cases: dict[str, int], mode: str) -> dict:
    summary = {"mode": mode, "strategies": {}, "acceptance": {}}
    paired = defaultdict(dict)
    for name in strategies:
        rows = [row for row in records if row["strategy"] == name and not row.get("control")]
        checks = [row for row in rows if row.get("check")]
        failures = [row for row in rows if row["status"] == "error"]
        compressions = [row for row in rows if row.get("context_status") == "compressed"]
        plain = [row for row in rows if row.get("context_status") != "compressed"]
        summary["strategies"][name] = {
            "quality": _quality(checks, "ok"),
            "answer_quality": _quality(checks, "answer_ok"),
            "early_quality": _quality([row for row in checks if row.get("early")], "ok"),
            "route_quality": _quality(checks, "route_ok"),
            "evidence_quality": _quality([row for row in checks if row.get("expected_route") == "knowledge"
                                           or row.get("route") == "knowledge"], "evidence_ok"),
            "critical_failures": [{"case": row["case"], "check": row["check"], "trial": row["trial"]}
                                  for row in checks if row.get("critical") and not row.get("score", {}).get("ok")],
            "errors": [{"case": row["case"], "trial": row["trial"], "turn": row["turn"], "error": row.get("error")}
                       for row in failures],
            "usage": _usage(rows),
            "latency": {
                "compressed": {key: _latency(compressions, key) for key in ("ttft_ms", "elapsed_ms")},
                "regular": {key: _latency(plain, key) for key in ("ttft_ms", "elapsed_ms")},
            },
        }
        sessions = defaultdict(list)
        for row in rows:
            if cases.get(row["case"], 0) >= 2:
                sessions[row["case"], row["trial"]].append(row)
        for key, events in sessions.items():
            used = _usage(events)["input_tokens"]["total"]
            actual = sum(event.get("context_status") == "compressed" for event in events)
            paired[key][name] = {
                "input_tokens": used if all(event["status"] != "error" for event in events) else None,
                "compressions": actual,
            }
    stats = summary["strategies"]
    full = stats.get("full", {}).get("quality", {}).get("rate")
    if full is not None:
        summary["acceptance"]["full_quality"] = full >= 0.90
    for name in ("rolling", "mem0"):
        if name not in stats or full is None or (actual := stats[name]["quality"]["rate"]) is None:
            continue
        summary["acceptance"][f"{name}_quality"] = actual >= 0.90 and full - actual <= 0.05 + 1e-12
        summary["acceptance"][f"{name}_critical"] = not stats[name]["critical_failures"]
    comparable = [(item["full"]["input_tokens"], item["rolling"]["input_tokens"]) for item in paired.values()
                  if {"full", "rolling"} <= item.keys() and item["rolling"]["compressions"] >= 2
                  and item["full"]["input_tokens"] is not None and item["rolling"]["input_tokens"] is not None]
    full_total = sum(item[0] for item in comparable)
    saving = 1 - sum(item[1] for item in comparable) / full_total if full_total else None
    summary["long_dialogues"] = {"pairs": len(comparable), "eligible": len(paired), "input_saving": saving,
                                 "sessions": [{"case": case, "trial": trial, "strategies": values}
                                              for (case, trial), values in sorted(paired.items())]}
    if mode == "e2e" and {"full", "rolling"} <= stats.keys():
        summary["acceptance"]["long_input_saving"] = saving is not None and len(comparable) == len(paired) and saving >= 0.20
    return summary


def markdown(summary: dict) -> str:
    mode = "固定输入回放" if summary["mode"] == "replay" else "实际问答链路"
    lines = [f"# 会话策略评测 · {mode}", "",
             "| 策略 | 通过检查点 | 早期记忆 | 输入 token | 错误轮次 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for name, info in summary["strategies"].items():
        quality, early = info["quality"], info["early_quality"]
        count = info["usage"]["input_tokens"]["total"]
        tokens = str(count) if count is not None else "未知"
        lines.append(f"| {name} | {quality['passed']}/{quality['count']} | {early['passed']}/{early['count']} | {tokens} | {len(info['errors'])} |")
    if summary["mode"] == "replay":
        lines.extend(("", "固定回放仅为检查点调用回答模型。其余轮次使用标准文本推进记忆，压缩调用仍计入用量。"))
    lines.extend(("", "## 验收指标", ""))
    for key, passed in summary["acceptance"].items():
        lines.append(f"- `{key}` {'通过' if passed else '未通过'}")
    return "\n".join(lines) + "\n"
