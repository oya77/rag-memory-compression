"""为固定用例核对答案字段、分流和逐项引用。"""

import re
import unicodedata

from .dataset import Check, Document, Source

_cite = re.compile(r"\[([1-9][0-9]?)\]")
_field = re.compile(r"^[\s*>#·\-•|]*(?:\d+[.)、]\s*)?([^:：\n]{1,30})[:：]\s*(.+)$")
_unit_value = re.compile(r"(\d+(?:\.\d+)?|[零〇一二三四五六七八九十百千万两]+)(?:元|人|册|天|分钟|小时)")
_unset = {"未设置", "没有设置", "尚未设置", "未设"}
_missing = re.compile(
    r"缺少(?:相关|可用|足够|资料|信息|依据|证据)|(?:无法|不能|难以|未能)(?:据此|从中)?(?:确认|确定|核实|判断)"
    r"|未(?:提及|说明|提供|查到|找到|记录)|没(?:有)?(?:检索到|找到|说明|提及|提供|记录|可用|相关)"
    r"|无(?:可用|相关)(?:资料|证据|信息|记录)|暂无(?:资料|信息|依据|证据|记录)|(?:资料|证据|信息)不足|不明确|未知"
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


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s*_`'\"“”「」『』。！!，,；;|]+", "", text)


def _value(text: str) -> str:
    body = _cite.sub("", text).strip()
    return normalize(re.split(r"[（(]", body, maxsplit=1)[0]).rstrip(".")


def _aliases(values: list[str]) -> set[str]:
    normalized = {_value(value) for value in values}
    # 检查点已在字段和问题中限定单位，允许答案只写数值。
    return normalized | {match[1] for value in normalized if (match := _unit_value.fullmatch(value))}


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
    labels: dict[str, list[str]] = {}
    for line in re.split(r"[\n；;]", answer):
        if match := _field.match(line.strip()):
            key, value = match.groups()
            labels.setdefault(normalize(key), []).append(value)
    citation_map = {str(citation.get("number")): citation for citation in citations}
    expected_by_key = []
    answer_ok = True
    evidence_ok = all(number in citation_map for number in _cite.findall(answer))
    for expected in check.values:
        key = normalize(expected.key)
        current_labels = (key, f"当前{key}", f"最新{key}", f"最终{key}", f"实际{key}")
        values = [value for label in current_labels for value in labels.get(label, [])]
        accepted, rejected = _aliases(expected.accept), _aliases(expected.reject)
        if (check.route == "chat" and not expected.sources
                and accepted & _unset and accepted <= _unset | {"未提供"}):
            accepted.add("无")
        given = [_value(value) for value in values]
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
        if not acknowledged and not check.values and not citations:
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


def _uses_sources(value: str, sources: list[Source], citations: dict[str, dict], docs: dict[str, Document]) -> bool:
    used = [citations[number] for number in _cite.findall(value) if number in citations]
    return (
        all(any(_matches_source(citation, source, docs) for citation in used) for source in sources)
        and all(any(_matches_source(citation, source, docs) for source in sources) for citation in used)
    )
