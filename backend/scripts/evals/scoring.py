"""为固定用例核对答案字段、分流和逐项引用。"""

import re

from app.ai.memory.experiments.scoring import (
    aliases, answer_fields, citation_mark as _cite, normalize, value_text, values_for_field,
)

from .dataset import Check, Document, Source

_unset = {"未设置", "没有设置", "尚未设置", "未设"}
_missing = re.compile(
    r"缺少(?:相关|可用|足够|资料|信息|依据|证据)|(?:无法|不能|难以|未能)(?:据此|从中)?(?:确认|确定|核实|判断)"
    r"|未(?:提及|说明|提供|查到|找到|记录)|没(?:有)?(?:检索到|找到|说明|提及|提供|记录|可用|相关)"
    r"|无(?:可用|相关)(?:资料|证据|信息|记录)|暂无(?:资料|信息|依据|证据|记录)|(?:资料|证据|信息)不足|不明确|未知"
    r"|(?:无法|不能|未能)(?:实时)?(?:查询|查看|获知|核对)|(?:没有|缺少|不具备)(?:实时|个人账户|馆藏库存)"
)
_sentences = re.compile(r"[。！？；;\n]")
_clauses = re.compile(r"[。！？；;\n，,]|但是|不过|然而|但")
_thousands = re.compile(r"(?<=\d)[,，](?=\d{3}(?:\D|$))")
_question = re.compile(r"^(?:馆内|图书室|场馆)?(?:是否|能否|可否|有无|有没有)")
_invented = {
    "会员年费": re.compile(r"(?:年费|每年)(?:为|是|需|约|[:：])*(?:人民币)?(?:\d+(?:\.\d+)?|[一二三四五六七八九十百千两]+)元"),
    "充电宝": re.compile(
        r"(?:可(?:以)?|能够|提供|支持|不能|无法|不可|不提供|不支持|没有)"
        r"(?:直接|现场|任何)?(?:租用|租借|借用|租)?充电宝"
        r"|充电宝(?:可以|可|能够|支持|不能|无法|不可)(?:租用|租借|租)"
    ),
}


def _matches_source(citation: dict, source: Source, docs: dict[str, Document]) -> bool:
    doc = docs[source.document]
    if citation.get("file_name") != doc.file or normalize(source.text) not in normalize(citation.get("text", "")):
        return False
    if source.section and source.section != citation.get("section"):
        section = citation.get("section") or ""
        if not section.endswith(source.section):
            return False
    return True


def score(
    check: Check, answer: str, route: str, citations: list[dict], docs: dict[str, Document],
    *, retrieval: dict | None = None,
) -> dict:
    labels = answer_fields(answer, (name for item in check.values for name in (item.key, *item.key_aliases)))
    citation_map = {str(citation.get("number")): citation for citation in citations}
    expected_by_key = []
    answer_ok = True
    evidence_ok = all(number in citation_map for number in _cite.findall(answer))
    cited = [citation_map[number] for number in _cite.findall(answer) if number in citation_map]
    missing_citations = _missing_sources(check.evidence, cited, docs)
    evidence_ok &= not missing_citations
    retrieved = (retrieval or {}).get("chunks", [])
    missing_retrieval = _missing_sources(check.sources(), retrieved, docs) if retrieval is not None else []
    retrieval_ok = (
        retrieval.get("top_k") == 3 and len(retrieved) <= 3 and not missing_retrieval
        if retrieval is not None and check.route == "knowledge" else None
    )
    for expected in check.values:
        values = values_for_field(labels, expected.key, expected.key_aliases)
        accepted, rejected = aliases(expected.accept), aliases(expected.reject)
        if (check.route == "chat" and not expected.sources
                and accepted & _unset and accepted <= _unset | {"未提供"}):
            accepted.add("无")
        given = [value_text(value) for value in values]
        matched = bool(given) and all(value in accepted for value in given)
        stale = any(value in rejected for value in given)
        answer_ok &= matched and not stale
        supported = not expected.sources or (
            bool(values) and all(_uses_sources(value, expected.sources, citation_map, docs) for value in values)
        )
        evidence_ok &= supported
        expected_by_key.append({"field": expected.key, "value": " / ".join(given), "ok": matched and not stale,
                                "stale": stale, "citation_ok": supported})
    text = normalize(answer)
    missing = []
    clauses = _clauses.split(_thousands.sub("", answer))
    for topic in check.missing:
        acknowledged = any(topic in sentence and _missing.search(sentence) for sentence in _sentences.split(answer))
        if not acknowledged and not check.values and not check.evidence and not citations:
            acknowledged = bool(_missing.search(answer))
        pattern = _invented.get(topic)
        invented = bool(pattern and any(pattern.search(clause) and not _question.match(clause) and not _missing.search(clause)
                                        for clause in map(normalize, clauses)))
        missing.append({"topic": topic, "ok": acknowledged and not invented})
        answer_ok &= acknowledged and not invented
    contains = all(normalize(word) in text for word in check.contains)
    forbidden = [word for word in check.forbidden if normalize(word) in text]
    answer_ok &= contains and not forbidden and bool(answer.strip())
    route_ok = route == check.route
    if check.route == "chat" or (check.missing and not check.values and not check.evidence):
        evidence_ok &= not citations and not _cite.search(answer)
    return {
        "ok": answer_ok and route_ok and evidence_ok and retrieval_ok is not False,
        "answer_ok": answer_ok if check.values or check.missing or check.contains or check.forbidden else None,
        "route_ok": route_ok,
        "evidence_ok": evidence_ok,
        "retrieval_ok": retrieval_ok,
        "missing_retrieval": missing_retrieval,
        "missing_citations": missing_citations,
        "fields": expected_by_key,
        "missing": missing,
        "forbidden": forbidden,
    }


def _missing_sources(sources: list[Source], chunks: list[dict], docs: dict[str, Document]) -> list[dict]:
    return [{"file": docs[source.document].file, "section": source.section, "text": source.text}
            for source in sources if not any(_matches_source(chunk, source, docs) for chunk in chunks)]


def _uses_sources(value: str, sources: list[Source], citations: dict[str, dict], docs: dict[str, Document]) -> bool:
    used = [citations[number] for number in _cite.findall(value) if number in citations]
    return (
        all(any(_matches_source(citation, source, docs) for citation in used) for source in sources)
        and all(any(_matches_source(citation, source, docs) for source in sources) for citation in used)
    )
