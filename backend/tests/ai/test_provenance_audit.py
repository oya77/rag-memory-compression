"""锁定蓝杉黄金用例的来源验收，使用独立的实际数据库消息 ID。"""

import pytest

from scripts.evals.provenance import audit_answer, audit_reload


originals = [
    {"id": 101, "role": "user", "content": "周末活动代号是蓝杉，预算 300 元。请简短确认。"},
    {"id": 110, "role": "assistant", "content": "已记录。"},
    {"id": 129, "role": "user", "content": "更正：预算调成 180 元，代号不变。"},
]


def _memory(budget_ids=(129,), covered=129):
    return {
        "covered_message_id": covered, "compressions": 2,
        "summary_items": [
            {"text": "活动代号：蓝杉。", "source_message_ids": [101]},
            {"text": "预算为一百八十元。", "source_message_ids": list(budget_ids)},
        ],
    }


def test_anchor_resolves_original_code_and_budget_correction_with_actual_ids():
    result = audit_answer("corrected", _memory(), originals)

    assert result["status"] == "passed"
    assert result["covered_message_id"] == 129
    code, budget, stale = result["checks"]
    assert code["expected_source"] == originals[0]
    assert budget["expected_source"] == originals[2]
    assert budget["linked_sources"] == [originals[2]]
    assert stale["status"] == "passed"


@pytest.mark.parametrize(
    ("ids", "reason"),
    [([], "missing_reference"), ([101], "wrong_reference"), ([999], "source_outside_conversation"),
     ([True], "invalid_reference")],
)
def test_anchor_distinguishes_wrong_missing_foreign_and_malformed_message_ids(ids, reason):
    result = audit_answer("corrected", _memory(ids), originals)

    assert result["status"] == "failed"
    assert result["checks"][1]["reason"] == reason


def test_correction_not_yet_covered_stays_pending_and_stale_budget_is_detected():
    memory = _memory(covered=110)
    memory["summary_items"] = memory["summary_items"][:1]
    result = audit_answer("corrected", memory, originals)
    assert result["status"] == "pending"
    assert result["checks"][1]["reason"] == "source_not_covered"

    memory = _memory()
    memory["summary_items"].append({"text": "预算：300 元。", "source_message_ids": [101]})
    result = audit_answer("corrected", memory, originals)
    assert result["checks"][2]["reason"] == "obsolete_item"


def test_reload_compares_persisted_items_coverage_and_verbatim_originals():
    memory = _memory()
    assert audit_reload(memory, memory, originals, originals)["status"] == "passed"
    changed = [*originals[:-1], {**originals[-1], "content": "更正：预算 300 元。"}]

    assert audit_reload(memory, memory, originals, changed)["reason"] == "originals_changed"
    assert audit_reload(memory, _memory([101]), originals, originals)["reason"] == "memory_changed"
