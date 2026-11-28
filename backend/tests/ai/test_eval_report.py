"""验证评测报告不会把局部、未知或失配的结果作为验收通过。"""

import pytest

from scripts.evals.report import aggregate, markdown


names = ["full", "recent", "rolling", "mem0"]
cases = {"long": 2}
turns = {"long": [None, "early", "critical"]}
controls = {"long": [None]}
zero = {"input_tokens": 0, "output_tokens": 0}


def _rows(mode="e2e", repeats=3):
    for name in names:
        for trial in range(1, repeats + 1):
            for control, expected in [(False, turns["long"]), (True, controls["long"])]:
                for turn, check in enumerate(expected, 1):
                    fixture = mode == "replay" and check is None
                    passed = not (name == "recent" and check == "early")
                    yield {
                        "mode": mode, "strategy": name, "case": "long", "trial": trial, "turn": turn,
                        "control": control, "check": check, "early": check == "early", "critical": check == "critical",
                        "status": "fixture_history" if fixture else "done", "route": "chat" if not fixture else None,
                        "score": {"ok": passed, "answer_ok": passed},
                        "context_status": "compressed" if name in ("rolling", "mem0") and not control and turn >= 2 else "unchanged",
                        "summary_usage": zero, "route_usage": zero,
                        "answer_usage": None if fixture else {"input_tokens": 100 if name == "full" else 75, "output_tokens": 1},
                        "embedding_input_tokens_estimate": 0,
                        "context_trace": {"mem0": {"embedding_tokens_estimate": 5, "written": 1, "recalled": 2,
                                                   "write_ms": 1.1, "search_ms": 1.2}} if name == "mem0" else {},
                    }


def _report(rows, mode="e2e", repeats=3, full_suite=True):
    return aggregate(list(rows), names, cases, mode, expected_turns=turns, expected_controls=controls,
                     repeats=repeats, full_suite=full_suite)


def test_e2e_rejects_a_baseline_that_actually_used_rolling_compression():
    rows = list(_rows())
    for row in rows:
        if row["strategy"] == "full":
            row["context_trace"] = {"compression_method": "rolling"}
    result = _report(rows)
    assert result["acceptance"]["full_execution"] is False
    assert result["strategies"]["full"]["errors"]
    assert result["completion"]["status"] == "failed"


def test_e2e_accepts_complete_paired_results_for_both_compression_methods():
    report = _report(_rows())

    assert report["completion"]["status"] == "passed"
    assert report["acceptance"]["rolling_early_advantage"]
    assert report["acceptance"]["mem0_early_advantage"]
    assert report["acceptance"]["long_input_saving"]
    assert report["acceptance"]["mem0_long_input_saving"]
    assert report["long_dialogues"]["by_strategy"]["mem0"]["input_saving"] == pytest.approx(0.25)
    assert report["strategies"]["mem0"]["usage"]["memory_embedding_input_tokens_estimate"] == 45
    assert report["strategies"]["mem0"]["memory_activity"]["written"] == 9


def test_measured_early_accuracy_must_improve_by_ten_points():
    rows = list(_rows())
    for row in rows:
        if row["strategy"] == "recent" and row["early"]:
            row["score"] = {"ok": True}

    report = _report(rows)

    assert report["acceptance"]["rolling_quality"]
    assert report["acceptance"]["rolling_early_advantage"] is False
    assert report["acceptance"]["mem0_early_advantage"] is False
    assert report["completion"]["status"] == "failed"


@pytest.mark.parametrize("condition", ["missing", "duplicate", "once", "subset"])
def test_incomplete_or_subset_never_receives_acceptance(condition):
    repeats = 1 if condition == "once" else 3
    rows = list(_rows(repeats=repeats))
    if condition == "missing":
        rows.pop()
    elif condition == "duplicate":
        rows.append(rows[-1])
    report = _report(rows, repeats=repeats, full_suite=condition != "subset")

    assert report["completion"]["status"] == "pending"
    assert report["acceptance"]["mem0_quality"] is None
    assert report["acceptance"]["mem0_long_input_saving"] is None


def test_replay_only_scores_quality_and_skips_fixture_answers_in_usage():
    report = _report(_rows("replay"), "replay")

    assert report["completion"]["status"] == "passed"
    assert report["acceptance"]["rolling_quality"]
    assert "long_input_saving" not in report["acceptance"]
    assert report["strategies"]["full"]["usage"]["input_tokens"]["total"] == 600
    assert report["strategies"]["full"]["retrieval_quality"] is None
    assert "固定回放仅在检查点调用回答模型" in markdown(report)


def test_missing_llm_usage_keeps_only_affected_token_saving_pending():
    rows = list(_rows())
    missing = next(row for row in rows if row["strategy"] == "mem0" and not row["control"])
    del missing["answer_usage"]

    report = _report(rows)

    assert report["acceptance"]["mem0_quality"]
    assert report["acceptance"]["long_input_saving"]
    assert report["acceptance"]["mem0_long_input_saving"] is None
    assert report["long_dialogues"]["by_strategy"]["mem0"]["pairs"] == 2
    assert report["strategies"]["mem0"]["usage"]["input_tokens"]["total"] is None
    assert report["completion"]["status"] == "pending"


def test_control_errors_and_unperformed_compressions_fail_acceptance():
    rows = list(_rows())
    control = next(row for row in rows if row["strategy"] == "mem0" and row["control"])
    control["status"] = "error"
    for row in rows:
        if row["strategy"] == "rolling":
            row["context_status"] = "unchanged"

    report = _report(rows)

    assert report["acceptance"]["mem0_critical"] is False
    assert report["acceptance"]["rolling_compressions"] is False
    assert report["acceptance"]["long_input_saving"] is None
    assert report["completion"]["status"] == "failed"


def test_missing_output_usage_leaves_e2e_results_pending():
    rows = list(_rows())
    missing = next(row for row in rows if row["strategy"] == "rolling" and not row["check"] and not row["control"])
    missing["answer_usage"] = {"input_tokens": 75, "output_tokens": None}

    report = _report(rows)

    assert report["acceptance"]["long_input_saving"]
    assert report["acceptance"]["rolling_usage_complete"] is None
    assert report["completion"]["status"] == "pending"


def test_failed_setup_turn_blocks_acceptance_even_when_all_checks_pass():
    rows = list(_rows())
    setup = next(row for row in rows if row["strategy"] == "mem0" and not row["check"] and not row["control"])
    setup["status"] = "error"

    report = _report(rows)

    assert report["acceptance"]["mem0_quality"]
    assert report["acceptance"]["mem0_execution"] is False
    assert report["completion"]["status"] == "failed"


def test_provenance_is_a_separate_e2e_gate_without_changing_answer_scores():
    rows = [row for row in _rows() if not row["control"]]
    checks = ["initial", "corrected", "resumed", "name_after_restart"]
    for row in rows:
        row["case"] = "budget_changes"
        if row["turn"] == 1:
            row["check"] = "initial"
        elif row["turn"] == 2:
            row["check"] = "corrected"
        else:
            row["check"] = "resumed"
    rows.extend({**row, "turn": 4, "check": "name_after_restart"}
                for row in rows[:] if row["check"] == "resumed")
    for row in rows:
        if row["strategy"] in ("rolling", "mem0"):
            key = "provenance_reload" if row["check"] == "resumed" else "provenance"
            row[key] = {"phase": row["check"], "status": "passed"}
    fault = next(row for row in rows if row["strategy"] == "mem0" and row["check"] == "corrected")
    fault["provenance"] = {"phase": "corrected", "status": "failed", "reason": "wrong_reference"}

    report = aggregate(rows, names, {"budget_changes": 2}, "e2e", repeats=3, full_suite=True,
                       expected_turns={"budget_changes": checks}, expected_controls={})

    assert report["acceptance"]["mem0_quality"]
    assert report["acceptance"]["rolling_provenance"]
    assert report["acceptance"]["mem0_provenance"] is False
    assert report["strategies"]["mem0"]["provenance"]["counts"]["failed"] == 1
