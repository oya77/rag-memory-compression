"""汇总逐轮结果，区分质量、服务失败和未知用量。"""

from collections import Counter, defaultdict
from math import ceil

from .provenance import answer_checks, reload_check

llm_fields = ("summary_usage", "route_usage", "rerank_usage", "answer_usage")


def _percentile(values: list[float], point: float) -> float | None:
    return sorted(values)[max(0, ceil(len(values) * point) - 1)] if values else None


def _latency(records: list[dict], key: str) -> dict:
    values = [record[key] for record in records if record.get(key) is not None and record["status"] == "done"]
    return {"count": len(values), "p50_ms": _percentile(values, 0.5), "p95_ms": _percentile(values, 0.95)}


def _usage(records: list[dict], mode: str) -> dict:
    result = {}
    for stage in llm_fields:
        values = [
            record.get(stage) or (
                {"input_tokens": 0, "output_tokens": 0}
                if (mode == "replay" and stage == "answer_usage" and record["status"] == "fixture_history")
                or (stage == "rerank_usage" and stage not in record and record["status"] != "error")
                else {}
            )
            for record in records
        ]
        result[stage] = {}
        for key in ("input_tokens", "output_tokens"):
            known = [number for item in values if (number := item.get(key)) is not None]
            result[stage][key] = {"known_sum": sum(known), "unknown_turns": len(values) - len(known)}
    for key in ("input_tokens", "output_tokens"):
        total = sum(result[stage][key]["known_sum"] for stage in llm_fields)
        unknown = sum(result[stage][key]["unknown_turns"] for stage in llm_fields)
        result[key] = {"known_sum": total, "unknown_stage_turns": unknown,
                       "total": total if records and not unknown else None}
    embedding = [record.get("embedding_input_tokens_estimate") for record in records]
    embedding = [0 if value is None and row.get("route") == "chat" else value
                 for row, value in zip(records, embedding)]
    result["embedding_input_tokens_estimate"] = (
        sum(embedding) if embedding and all(value is not None for value in embedding) else None
    )
    return result


def _quality(records: list[dict], field: str) -> dict:
    passed = sum(_passed(record, field) for record in records)
    return {"passed": passed, "count": len(records), "rate": passed / len(records) if records else None}


def _passed(record: dict, field: str = "ok") -> bool:
    return record["status"] == "done" and bool(record.get("score", {}).get(field))


def _turn_keys(expected_turns: dict, expected_controls: dict, repeats: int) -> set[tuple]:
    return {
        (case, trial, turn, control, check)
        for control, sessions in ((False, expected_turns), (True, expected_controls))
        for case, checks in sessions.items()
        for trial in range(1, repeats + 1)
        for turn, check in enumerate(checks, 1)
    }


def _coverage(rows: list[dict], expected: set[tuple], mode: str) -> dict:
    observed = Counter((row["case"], row["trial"], row["turn"], bool(row.get("control")), row.get("check"))
                       for row in rows)
    missing = expected - observed.keys()
    unexpected = observed.keys() - expected
    duplicates = sum(count - 1 for count in observed.values())
    invalid = sum(
        row.get("mode") != mode or (
            row["status"] not in ("done", "error")
            and not (mode == "replay" and row["status"] == "fixture_history" and not row.get("check"))
        )
        for row in rows
    )
    return {
        "expected": len(expected), "observed": len(rows), "missing": len(missing),
        "unexpected": len(unexpected), "duplicates": duplicates, "invalid": invalid,
        "complete": bool(expected) and not (missing or unexpected or duplicates or invalid),
    }


def _memory_activity(records: list[dict], strategy: str) -> dict | None:
    if strategy != "mem0":
        return None
    values = [row.get("memory_usage") or (row.get("context_trace") or {}).get("mem0") or {} for row in records]
    result = {}
    for key in ("written", "recalled", "write_ms", "search_ms", "embedding_tokens_estimate"):
        numbers = [number for item in values if (number := item.get(key)) is not None]
        result[key] = round(sum(numbers), 2) if values and len(numbers) == len(values) else None
    return result


def _local_compression(records: list[dict]) -> dict:
    active = [row for row in records if (row.get("context_trace") or {}).get("llmlingua")]
    milliseconds = [row["context_ms"] for row in active if row.get("context_ms") is not None]
    models = [row["context_trace"]["llmlingua"] for row in active if row["context_trace"]["llmlingua"].get("called_model")]
    inference = [item["inference_ms"] for item in models if item.get("inference_ms") is not None]
    return {"attempts": len(active), "prepare_ms_p50": _percentile(milliseconds, 0.5),
            "prepare_ms_p95": _percentile(milliseconds, 0.95), "classifier_calls": len(models),
            "classifier_input_tokens": sum(item["classifier_input_tokens"] for item in models),
            "inference_ms_p50": _percentile(inference, 0.5)}


def _input_saving(paired: dict, eligible: set[tuple], name: str, cases: dict[str, int]) -> dict:
    comparison = []
    for case, trial in eligible:
        values = paired.get((case, trial), {})
        full = values.get("full", {}).get("input_tokens")
        variant = values.get(name, {})
        if full is not None and variant.get("input_tokens") is not None and variant["compressions"] >= cases[case]:
            comparison.append((full, variant["input_tokens"]))
    full_total = sum(full for full, _ in comparison)
    saving = 1 - sum(active for _, active in comparison) / full_total if full_total else None
    return {"pairs": len(comparison), "eligible": len(eligible), "input_saving": saving}


def _provenance(rows: list[dict], repeats: int) -> dict:
    phases = (*answer_checks, reload_check)
    expected = {(trial, phase) for trial in range(1, repeats + 1) for phase in phases}
    findings = {}
    for row in rows:
        phase = row.get("check")
        if row["case"] != "budget_changes" or phase not in phases:
            continue
        audit = row.get("provenance_reload" if phase == reload_check else "provenance")
        if audit and audit.get("phase") == phase:
            findings[(row["trial"], phase)] = audit
    counts = Counter(result["status"] for result in findings.values())
    failures = [
        {"trial": trial, "phase": phase, "reason": result.get("reason"),
         "checks": [{"field": check.get("field"), "reason": check.get("reason")}
                     for check in result.get("checks", []) if check["status"] == "failed"]}
        for (trial, phase), result in sorted(findings.items()) if result["status"] == "failed"
    ]
    status = "failed" if failures else "pending"
    if expected and expected == findings.keys() and counts["passed"] == len(expected):
        status = "passed"
    return {"status": status, "expected": len(expected), "counts": {
        **{name: counts[name] for name in ("passed", "failed", "pending")},
        "missing": len(expected - findings.keys()),
    }, "failures": failures}


def aggregate(
    records: list[dict], strategies: list[str], cases: dict[str, int], mode: str, *,
    expected_turns: dict[str, list[str | None]] | None = None,
    expected_controls: dict[str, list[str | None]] | None = None,
    repeats: int | None = None, full_suite: bool = False,
) -> dict:
    expected = _turn_keys(expected_turns or {}, expected_controls or {}, repeats or 0)
    coverage = {}
    paired = defaultdict(dict)
    stats = {}
    for name in strategies:
        all_rows = [row for row in records if row["strategy"] == name]
        rows = [row for row in all_rows if not row.get("control")]
        checks = [row for row in rows if row.get("check")]
        failures = [row for row in all_rows if row["status"] == "error" or (
            mode == "e2e" and (actual := (row.get("context_trace") or {}).get("compression_method")) is not None
            and actual != name
        )]
        control_failures = [row for row in all_rows if row.get("control") and (
            row["status"] == "error" or row.get("context_status") == "fallback"
        )]
        compressions = [row for row in rows if row.get("context_status") == "compressed"]
        plain = [row for row in rows if row.get("context_status") != "compressed"]
        coverage[name] = _coverage(all_rows, expected, mode)
        usage = _usage(rows, mode)
        activity = _memory_activity(rows, name)
        if activity is not None:
            usage["memory_embedding_input_tokens_estimate"] = activity["embedding_tokens_estimate"]
        stats[name] = {
            "quality": _quality(checks, "ok"),
            "answer_quality": _quality(
                [row for row in checks if row.get("score", {}).get("answer_ok") is not None], "answer_ok",
            ),
            "early_quality": _quality([row for row in checks if row.get("early")], "ok"),
            "route_quality": _quality(checks, "route_ok"),
            "evidence_quality": _quality([row for row in checks if row.get("expected_route") == "knowledge"
                                           or row.get("route") == "knowledge"], "evidence_ok"),
            "retrieval_quality": _quality(
                [row for row in checks if row.get("expected_route") == "knowledge"], "retrieval_ok",
            ) if mode == "e2e" else None,
            "critical_failures": [{"case": row["case"], "check": row["check"], "trial": row["trial"]}
                                  for row in checks if row.get("critical") and not _passed(row)],
            "control_failures": [{"case": row["case"], "trial": row["trial"], "turn": row["turn"]}
                                 for row in control_failures],
            "errors": [{"case": row["case"], "trial": row["trial"], "turn": row["turn"],
                        "error": row.get("error") or "实际上下文方案与评测组不一致"}
                       for row in failures],
            "usage": usage,
            "memory_activity": activity,
            "latency": {
                "compressed": {key: _latency(compressions, key) for key in ("ttft_ms", "elapsed_ms")},
                "regular": {key: _latency(plain, key) for key in ("ttft_ms", "elapsed_ms")},
            },
        }
        if mode == "e2e" and "budget_changes" in cases and name in ("rolling", "mem0"):
            stats[name]["provenance"] = _provenance(rows, repeats or 0)
        if name == "llmlingua":
            stats[name]["local_compression"] = _local_compression(rows)
        sessions = defaultdict(list)
        for row in rows:
            if cases.get(row["case"], 0):
                sessions[row["case"], row["trial"]].append(row)
        for key, events in sessions.items():
            used = _usage(events, mode)["input_tokens"]["total"]
            actual = sum(event.get("context_status") == "compressed" and event["status"] != "error"
                         for event in events)
            paired[key][name] = {
                "input_tokens": used if all(event["status"] != "error" for event in events) else None,
                "compressions": actual,
            }

    eligible_run = full_suite and repeats is not None and repeats >= 3
    compression_sessions = {(case, trial) for case, trial, _, control, _ in expected
                            if not control and cases.get(case, 0)}
    long_sessions = {key for key in (compression_sessions if expected else paired) if cases[key[0]] >= 2}
    acceptance = {}

    def ready(name: str) -> bool:
        return eligible_run and coverage.get(name, {}).get("complete", False)

    for name, info in stats.items():
        acceptance[f"{name}_execution"] = not info["errors"] if ready(name) else None
        if mode == "e2e":
            usage = info["usage"]
            known = [usage["input_tokens"]["total"], usage["output_tokens"]["total"],
                     usage["embedding_input_tokens_estimate"]]
            if name == "mem0":
                known.append(usage["memory_embedding_input_tokens_estimate"])
            acceptance[f"{name}_usage_complete"] = True if ready(name) and None not in known else None

    full = stats.get("full", {}).get("quality", {}).get("rate")
    recent_early = stats.get("recent", {}).get("early_quality", {}).get("rate")
    if "full" in stats:
        acceptance["full_quality"] = full >= 0.90 if ready("full") and full is not None else None
        acceptance["full_critical"] = not (stats["full"]["critical_failures"] or stats["full"]["control_failures"]) if ready("full") else None
    savings = {}
    for name in ("rolling", "mem0", "llmlingua"):
        if name in stats:
            actual = stats[name]["quality"]["rate"]
            early = stats[name]["early_quality"]["rate"]
            acceptance[f"{name}_quality"] = (
                actual >= 0.90 and full - actual <= 0.05 + 1e-12
                if ready("full") and ready(name) and full is not None and actual is not None else None
            )
            acceptance[f"{name}_early_advantage"] = (
                early - recent_early >= 0.10 - 1e-12
                if ready("recent") and ready(name) and recent_early is not None and early is not None else None
            )
            acceptance[f"{name}_critical"] = not (
                stats[name]["critical_failures"] or stats[name]["control_failures"]
            ) if ready(name) else None
            if (provenance := stats[name].get("provenance")) is not None:
                result = provenance["status"]
                acceptance[f"{name}_provenance"] = result == "passed" if ready(name) and result != "pending" else None
            acceptance[f"{name}_compressions"] = all(
                paired.get(key, {}).get(name, {}).get("compressions", 0) >= cases[key[0]]
                for key in compression_sessions
            ) if ready(name) and compression_sessions else None
            if mode == "e2e":
                saving = _input_saving(paired, long_sessions, name, cases)
                savings[name] = saving
                gate = "long_input_saving" if name == "rolling" else f"{name}_long_input_saving"
                acceptance[gate] = (
                    saving["input_saving"] >= 0.20 - 1e-12
                    if ready("full") and ready(name) and saving["input_saving"] is not None
                    and saving["pairs"] == saving["eligible"] else None
                )

    has_baselines = {"full", "recent", "rolling"} <= stats.keys()
    if False in acceptance.values():
        status = "failed"
    elif not has_baselines or not acceptance or None in acceptance.values():
        status = "pending"
    else:
        status = "passed"
    rolling = savings.get("rolling", {"pairs": 0, "eligible": len(long_sessions), "input_saving": None})
    return {
        "mode": mode, "strategies": stats, "acceptance": acceptance,
        "completion": {"status": status, "full_suite": full_suite, "repeats": repeats,
                       "required_repeats": 3, "coverage": coverage},
        "long_dialogues": {
            **rolling, "by_strategy": savings,
            "sessions": [{"case": case, "trial": trial, "strategies": values}
                         for (case, trial), values in sorted(paired.items()) if (case, trial) in long_sessions],
        },
    }


def markdown(summary: dict) -> str:
    mode = "固定输入回放" if summary["mode"] == "replay" else "实际问答链路"
    status = {"passed": "通过", "failed": "未通过", "pending": "待验收"}[summary["completion"]["status"]]
    lines = [f"# 会话历史压缩评测 · {mode}", "", f"**{status}**", "",
             "| 评测组 | 通过检查点 | 分流 | 召回 | 引用 | 早期记忆 | LLM 输入 token | LLM 输出 token | 文档向量估算 | Mem0 向量估算 | 错误轮次 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]

    def display(number: int | None) -> str:
        return str(number) if number is not None else "未知"

    def fraction(metric: dict | None) -> str:
        return f"{metric['passed']}/{metric['count']}" if metric is not None else "不适用"

    for name, info in summary["strategies"].items():
        quality, early = info["quality"], info["early_quality"]
        usage = info["usage"]
        mem0 = display(usage.get("memory_embedding_input_tokens_estimate")) if name == "mem0" else "—"
        lines.append(
            f"| {name} | {fraction(quality)} | {fraction(info['route_quality'])} "
            f"| {fraction(info['retrieval_quality'])} | {fraction(info['evidence_quality'])} | {fraction(early)} "
            f"| {display(usage['input_tokens']['total'])} | {display(usage['output_tokens']['total'])} "
            f"| {display(usage['embedding_input_tokens_estimate'])} | {mem0} | {len(info['errors'])} |"
        )
    if summary["mode"] == "replay":
        lines.extend(("", "固定回放仅在检查点调用回答模型，并使用标注的证据片段。其余轮次用参考文本推进会话。"))
    lines.extend(("", "通过数为自动检查结果。开放式回答的含义可用逐轮记录中的 reference_answer 核对。"))
    if activity := summary["strategies"].get("llmlingua", {}).get("local_compression"):
        p50 = activity["prepare_ms_p50"]
        time = f"{p50:g} ms" if p50 is not None else "未知"
        inference = activity["inference_ms_p50"]
        elapsed = f"{inference:g} ms" if inference is not None else "未知"
        lines.extend(("", f"LLMLingua-2 本地压缩 {activity['attempts']} 次，准备上下文耗时中位数 {time}。"
                      f"分类器推理 {activity['classifier_calls']} 次，输入 {activity['classifier_input_tokens']} token，"
                      f"推理耗时中位数 {elapsed}。表中的 LLM 用量统计生成模型的实际调用。"))
    if summary["long_dialogues"]["by_strategy"]:
        lines.extend(("", "## 配对长会话输入节省比例", ""))
        for name, saving in summary["long_dialogues"]["by_strategy"].items():
            amount = saving["input_saving"]
            percent = f"{amount:.1%}" if amount is not None else "未知"
            lines.append(f"- `{name}` 为 **{percent}**，可配对 {saving['pairs']}/{saving['eligible']}。")
    sources = {name: info["provenance"] for name, info in summary["strategies"].items() if "provenance" in info}
    if sources:
        lines.extend(("", "## 蓝杉会话原话核对", ""))
        for name, info in sources.items():
            counts = info["counts"]
            lines.append(f"- `{name}` 已通过 {counts['passed']}/{info['expected']}，失败 {counts['failed']}，"
                         f"待核对 {counts['pending'] + counts['missing']}。原消息及引用 ID 见逐轮记录。")
    lines.extend(("", "## 验收指标", ""))
    gate_status = {True: "通过", False: "未通过", None: "待验收"}
    for key, passed in summary["acceptance"].items():
        lines.append(f"- `{key}` {gate_status[passed]}")
    return "\n".join(lines) + "\n"
