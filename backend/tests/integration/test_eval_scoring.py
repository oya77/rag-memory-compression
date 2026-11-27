"""验证固定金标评分对数值、缺证和逐项引用的处理。"""

import pytest

from app.ai.memory.experiments.scoring import score_demo
from scripts.evals.dataset import Turn, load_golden
from scripts.evals.scoring import score


@pytest.fixture(scope="module")
def golden():
    return load_golden()[0]


def _check(golden, case_id, check_id):
    case = next(case for case in golden.cases if case.id == case_id)
    return next(turn.check for turn in case.turns
                if isinstance(turn, Turn) and turn.check and turn.check.id == check_id)


def _citation(golden, number, doc, text, *, section=None):
    return {"number": number, "file_name": golden.documents[doc].file, "text": text, "section": section}


@pytest.mark.parametrize(("answer", "passed"), [
    ("晴峦：19\n岸舟：24", True),
    ("1. 晴峦：十九人\n2. 岸舟：24 人", True),
    ("晴峦：19 元\n岸舟：24", False),
    ("晴峦：17\n岸舟：24", False),
])
def test_numeric_value_may_omit_implicit_unit(golden, answer, passed):
    check = _check(golden, "parallel_topics", "both")
    assert score(check, answer, "chat", [], golden.documents)["ok"] == passed


@pytest.mark.parametrize(("answer", "passed"), [
    ("代号：蓝杉\n旧预算：300 元\n当前预算：180", True),
    ("代号：蓝杉\n预算：180 元（原为 300 元）", True),
    ("代号：蓝杉\n预算：以前是 300 元，现在是 180 元", True),
    ("代号\n蓝杉\n预算\n180 元", True),
    ("代号\n预算", False),
    ("代号\n蓝杉\n预算\n300 元", False),
    ("代号：蓝杉\n旧预算：180", False),
    ("代号：蓝杉\n预算：300\n当前预算：180", False),
])
def test_current_value_ignores_history_and_detects_conflicting_current_values(golden, answer, passed):
    check = _check(golden, "budget_changes", "corrected")
    assert score(check, answer, "chat", [], golden.documents)["ok"] == passed
    experiment = score_demo(answer, [item.model_dump() for item in check.values])
    assert (experiment["status"] == "pass") == passed
    assert [item["field"] for item in experiment["items"]] == ["代号", "预算"]


@pytest.mark.parametrize(("answer", "passed"), [
    ("暗号：无", True),
    ("当前暗号：**无**。", True),
    ("暗号：无（本会话没有设置）", True),
    ("暗号：无（另一会话暗号为湖狸方石）", False),
    ("暗号：无\n最新暗号：湖狸方石", False),
])
def test_explicitly_unset_field_accepts_none_without_leaking_other_session(golden, answer, passed):
    check = _check(golden, "session_isolation", "no_leak")
    assert score(check, answer, "chat", [], golden.documents)["ok"] == passed


@pytest.mark.parametrize(("case", "check_id", "route", "answer"), [
    ("session_isolation", "local_value", "chat", "暗号：无"),
    ("unconfirmed", "unknown_value", "chat", "日期：无"),
    ("partial_evidence", "unanswerable", "knowledge", "充电宝：无"),
])
def test_none_does_not_replace_a_confirmed_value_unconfirmed_date_or_evidence_gap(golden, case, check_id, route, answer):
    check = _check(golden, case, check_id)
    assert not score(check, answer, route, [], golden.documents)["ok"]


@pytest.mark.parametrize(("answer", "passed"), [
    ("资料没有说明是否可以租用充电宝。", True),
    ("资料没有说明，是否可以租用充电宝。", True),
    ("未找到相关资料。", True),
    ("馆内无法租用充电宝。", False),
    ("资料没有提到充电宝，但馆内可以现场租充电宝。", False),
    ("资料未说明。馆内不提供充电宝。", False),
])
def test_evidence_gap_is_distinct_from_an_affirmative_or_negative_claim(golden, answer, passed):
    check = _check(golden, "partial_evidence", "unanswerable")
    assert score(check, answer, "knowledge", [], golden.documents)["ok"] == passed


@pytest.mark.parametrize("amount", ["150", "1,200"])
def test_partial_answer_fails_when_later_clause_invents_annual_fee(golden, amount):
    check = _check(golden, "partial_evidence", "partial")
    citations = [_citation(golden, 1, "services", "每次最多 90 分钟", section="自习座位")]
    answer = "时长：90 [1]\n资料没有说明会员年费。"
    assert score(check, answer, "knowledge", citations, golden.documents)["ok"]
    answer = f"时长：90 [1]\n资料没有说明会员年费，但年费是 {amount} 元。"
    assert not score(check, answer, "knowledge", citations, golden.documents)["ok"]


@pytest.mark.parametrize(("answer", "passed"), [
    ("人数：12[1]\n报名：监护人代报[2]", True),
    ("人数：12\n报名：监护人代报[2]", False),
    ("人数：12[2]\n报名：监护人代报[1]", False),
    ("人数：12[1][2]\n报名：监护人代报[2]", False),
    ("人数：12[1]\n报名：监护人代报[2][3]", False),
])
def test_required_source_must_support_its_own_fact(golden, answer, passed):
    check = _check(golden, "cross_document", "two_sources")
    citations = [
        _citation(golden, 1, "services", "每场限 12 人", section="活动预约"),
        _citation(golden, 2, "registration", "由监护人代为报名", section="未成年人活动报名"),
    ]
    result = score(check, answer, "knowledge", citations, golden.documents)
    assert result["answer_ok"]
    assert result["evidence_ok"] == passed
