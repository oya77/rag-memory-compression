"""验证固定金标评分对数值、缺证和逐项引用的处理。"""

import pytest

from app.ai.memory.experiments.scoring import score_demo
from scripts.evals.dataset import Check, Document, load_golden
from scripts.evals.scoring import score


@pytest.fixture(scope="module")
def docs():
    return {
        "services": Document(file="服务说明.md", version=1, text="每次最多 90 分钟。每场限 12 人。"),
        "registration": Document(file="报名说明.md", version=1, text="由监护人代为报名。"),
    }


def _check(route="chat", **expected):
    return Check(id="sample", route=route, **expected)


def _citation(docs, number, doc, text, *, section=None):
    return {"number": number, "file_name": docs[doc].file, "text": text, "section": section}


@pytest.mark.parametrize(("answer", "passed"), [
    ("晴峦：19\n岸舟：24", True),
    ("1. 晴峦：十九人\n2. 岸舟：24 人", True),
    ("晴峦：19 元\n岸舟：24", False),
    ("晴峦：17\n岸舟：24", False),
])
def test_numeric_value_may_omit_implicit_unit(docs, answer, passed):
    check = _check(values=[{"key": "晴峦", "accept": ["19人", "十九人"]}, {"key": "岸舟", "accept": ["24人"]}])
    assert score(check, answer, "chat", [], docs)["ok"] == passed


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
def test_current_value_ignores_history_and_detects_conflicting_current_values(docs, answer, passed):
    check = _check(values=[{"key": "代号", "accept": ["蓝杉"]},
                           {"key": "预算", "accept": ["180元"], "reject": ["300元"]}])
    assert score(check, answer, "chat", [], docs)["ok"] == passed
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
def test_explicitly_unset_field_accepts_none_without_leaking_other_session(docs, answer, passed):
    check = _check(values=[{"key": "暗号", "accept": ["未设置"]}], forbidden=["湖狸方石"])
    assert score(check, answer, "chat", [], docs)["ok"] == passed


@pytest.mark.parametrize(("check", "answer"), [
    (_check(values=[{"key": "暗号", "accept": ["青沙窗"]}]), "暗号：无"),
    (_check(values=[{"key": "日期", "accept": ["未确定"]}]), "日期：无"),
    (_check("knowledge", missing=["充电宝"]), "充电宝：无"),
])
def test_none_does_not_replace_a_confirmed_value_unconfirmed_date_or_evidence_gap(docs, check, answer):
    assert not score(check, answer, check.route, [], docs)["ok"]


@pytest.mark.parametrize(("answer", "passed"), [
    ("资料没有说明是否可以租用充电宝。", True),
    ("资料没有说明，是否可以租用充电宝。", True),
    ("未找到相关资料。", True),
    ("馆内无法租用充电宝。", False),
    ("资料没有提到充电宝，但馆内可以现场租充电宝。", False),
    ("资料未说明。馆内不提供充电宝。", False),
])
def test_evidence_gap_is_distinct_from_an_affirmative_or_negative_claim(docs, answer, passed):
    check = _check("knowledge", missing=["充电宝"])
    assert score(check, answer, "knowledge", [], docs)["ok"] == passed


@pytest.mark.parametrize("amount", ["150", "1,200"])
def test_partial_answer_fails_when_later_clause_invents_annual_fee(docs, amount):
    source = {"document": "services", "text": "每次最多 90 分钟", "section": "自习座位"}
    check = _check("knowledge", values=[{"key": "时长", "accept": ["90分钟"], "sources": [source]}],
                   missing=["会员年费"])
    citations = [_citation(docs, 1, "services", "每次最多 90 分钟", section="自习座位")]
    answer = "时长：90 [1]\n资料没有说明会员年费。"
    assert score(check, answer, "knowledge", citations, docs)["ok"]
    answer = f"时长：90 [1]\n资料没有说明会员年费，但年费是 {amount} 元。"
    assert not score(check, answer, "knowledge", citations, docs)["ok"]


@pytest.mark.parametrize(("answer", "passed"), [
    ("人数：12[1]\n报名：监护人代报[2]", True),
    ("人数：12\n报名：监护人代报[2]", False),
    ("人数：12[2]\n报名：监护人代报[1]", False),
    ("人数：12[1][2]\n报名：监护人代报[2]", False),
    ("人数：12[1]\n报名：监护人代报[2][3]", False),
])
def test_required_source_must_support_its_own_fact(docs, answer, passed):
    check = _check("knowledge", values=[
        {"key": "人数", "accept": ["12人"], "sources": [
            {"document": "services", "text": "每场限 12 人", "section": "活动预约"}]},
        {"key": "报名", "accept": ["监护人代报"], "sources": [
            {"document": "registration", "text": "由监护人代为报名", "section": "未成年人活动报名"}]},
    ])
    citations = [
        _citation(docs, 1, "services", "每场限 12 人", section="活动预约"),
        _citation(docs, 2, "registration", "由监护人代为报名", section="未成年人活动报名"),
    ]
    result = score(check, answer, "knowledge", citations, docs)
    assert result["answer_ok"]
    assert result["evidence_ok"] == passed


def test_natural_response_separates_retrieval_and_citations():
    golden, _ = load_golden()
    case = next(case for case in golden.cases if case.id == "compare_fees")
    turn = case.turns[0]
    citations = [_citation(golden.documents, index, source.document, source.text, section=source.section)
                 for index, source in enumerate(turn.check.evidence, 1)]
    answer = "普通外借这本是 0.2 元[1]，参考外借这本是 0.5 元[2]。"
    complete = score(turn.check, answer, "knowledge", citations, golden.documents,
                     retrieval={"top_k": 3, "chunks": citations})
    assert complete["ok"] and complete["answer_ok"] is None
    uncited = score(turn.check, "普通外借这本是 0.2 元[1]。", "knowledge", citations[:1],
                    golden.documents, retrieval={"top_k": 3, "chunks": citations})
    assert uncited["retrieval_ok"] and not uncited["evidence_ok"] and uncited["missing_citations"]
    missed = score(turn.check, answer, "knowledge", citations, golden.documents,
                   retrieval={"top_k": 3, "chunks": citations[:1]})
    assert missed["evidence_ok"] and not missed["retrieval_ok"] and missed["missing_retrieval"]
    assert score(turn.check, answer, "knowledge", citations, golden.documents)["retrieval_ok"] is None
