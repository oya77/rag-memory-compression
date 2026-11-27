"""为固定用例核对答案字段、分流和逐项引用。"""

import re
import unicodedata

from .dataset import Check, Document, Source

_cite = re.compile(r"\[([1-9][0-9]?)\]")
_field = re.compile(r"^[\s*>#·\-•|]*([^:：\n]{1,30})[:：]\s*(.+)$")
_missing = re.compile(r"缺少|无法|不能确认|未提及|未说明|未提供|没(?:有)?(?:检索到|找到|说明|提及|提供|记录|可用|相关)|无(?:法|可用|相关)|暂无|不足|不明确")
_invented = {
    "会员年费": re.compile(r"会员年费(?:为|是|需|约|[:：])?\s*(?:人民币)?\s*(?:\d+|[一二三四五六七八九十百千两]+)\s*元"),
    "充电宝": re.compile(r"(?:馆内)?(?:可以|能够|提供|支持)(?:租用|租借|借用|租)?充电宝|充电宝(?:可以|能够|支持)(?:租用|租借|租)")
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s*_`'\"“”「」『』。！!，,；;|]+", "", text)


def _value(text: str) -> str:
    body = _cite.sub("", text).strip()
    return normalize(re.split(r"[（(]", body, maxsplit=1)[0])


def _matches_source(citation: dict, source: Source, docs: dict[str, Document]) -> bool:
    doc = docs[source.document]
    if citation.get("file_name") != doc.file or normalize(source.text) not in normalize(citation.get("text", "")):
        return False
    if source.section and source.section != citation.get("section"):
        section = citation.get("section") or ""
        if not section.endswith(source.section):
            return False
    return True


def score(check: Check, answer: str, route: str, citations: list[dict], docs: dict[str, Document]) -> dict:
    labels = {}
    for line in re.split(r"[\n；;]", answer):
        if match := _field.match(line.strip()):
            key, value = match.groups()
            labels[normalize(key)] = value
    citation_map = {str(citation.get("number")): citation for citation in citations}
    expected_by_key = []
    answer_ok = True
    evidence_ok = True
    for expected in check.values:
        key = normalize(expected.key)
        value = labels.get(key)
        if value is None:
            value = next((value for name, value in labels.items() if name.endswith(key)), "")
        given = _value(value)
        matched = given in {_value(alias) for alias in expected.accept}
        stale = given in {_value(alias) for alias in expected.reject}
        answer_ok &= matched and not stale
        used = [citation_map[n] for n in _cite.findall(value) if n in citation_map]
        supported = all(any(_matches_source(citation, source, docs) for citation in used)
                        for source in expected.sources)
        evidence_ok &= supported
        expected_by_key.append({"field": expected.key, "value": given, "ok": matched and not stale,
                                "stale": stale, "citation_ok": supported})
    text = normalize(answer)
    missing = []
    for topic in check.missing:
        clauses = re.split(r"[。；;\n]", answer)
        acknowledged = any(topic in clause and _missing.search(clause) for clause in clauses)
        if not acknowledged and not check.values and not citations:
            acknowledged = bool(_missing.search(answer))
        pattern = _invented.get(topic)
        invented = bool(pattern and pattern.search(text))
        missing.append({"topic": topic, "ok": acknowledged and not invented})
        answer_ok &= acknowledged and not invented
    contains = all(normalize(word) in text for word in check.contains)
    forbidden = [word for word in check.forbidden if normalize(word) in text]
    answer_ok &= contains and not forbidden and bool(answer.strip())
    route_ok = route == check.route
    if check.route == "chat" or (check.missing and not check.values):
        evidence_ok &= not citations and not _cite.search(answer)
    return {
        "ok": answer_ok and route_ok and evidence_ok,
        "answer_ok": answer_ok,
        "route_ok": route_ok,
        "evidence_ok": evidence_ok,
        "fields": expected_by_key,
        "missing": missing,
        "forbidden": forbidden,
    }
