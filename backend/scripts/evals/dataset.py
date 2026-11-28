"""加载读者服务语料、长对话及其预期证据。"""

import json
import re
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.ai.memory.experiments.fixtures import fixture_path as golden_path

label = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
nonempty = Annotated[str, Field(min_length=1)]


class FixtureModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Document(FixtureModel):
    file: nonempty
    version: Annotated[int, Field(ge=1)]
    text: nonempty


class Source(FixtureModel):
    document: label
    text: nonempty
    section: str | None = None


class ExpectedValue(FixtureModel):
    key: nonempty
    key_aliases: list[nonempty] = Field(default_factory=list)
    accept: Annotated[list[nonempty], Field(min_length=1)]
    reject: list[nonempty] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)


class Check(FixtureModel):
    id: label
    route: Literal["chat", "knowledge"]
    values: list[ExpectedValue] = Field(default_factory=list)
    evidence: list[Source] = Field(default_factory=list)
    missing: list[nonempty] = Field(default_factory=list)
    contains: list[nonempty] = Field(default_factory=list)
    forbidden: list[nonempty] = Field(default_factory=list)
    early: bool = False
    critical: bool = False

    @model_validator(mode="after")
    def has_expectation(self):
        if not (self.values or self.evidence or self.missing or self.contains):
            raise ValueError("检查点必须声明答案预期")
        keys = [value.key for value in self.values]
        if len(set(keys)) != len(keys):
            raise ValueError("检查点的答案字段必须唯一")
        return self

    def sources(self) -> list[Source]:
        return [*self.evidence, *(source for value in self.values for source in value.sources)]


class Replacement(FixtureModel):
    previous: label = Field(alias="from")
    current: label = Field(alias="to")


class Turn(FixtureModel):
    user: Annotated[str, Field(min_length=1, max_length=24000)]
    assistant: nonempty
    check: Check | None = None
    restart_before: bool = False
    replace_before: Replacement | None = None


class Case(FixtureModel):
    id: label
    title: nonempty
    turns: Annotated[list[Turn], Field(min_length=1)]
    documents: list[label] = Field(default_factory=list)
    other_session: list[Turn] = Field(default_factory=list)
    min_compressions: Annotated[int, Field(ge=0)] = 0


class Golden(FixtureModel):
    version: Literal[2]
    demo_case: label
    demo_check: label
    documents: dict[label, Document]
    cases: Annotated[list[Case], Field(min_length=12)]

    @model_validator(mode="after")
    def references_are_valid(self):
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("会话用例 ID 必须唯一")
        if len({document.file for document in self.documents.values()}) != len(self.documents):
            raise ValueError("同一批金标的文件名必须唯一")
        for case in self.cases:
            self._validate_case(case)
        stats = self.stats()
        if len(self.documents) != 10 or stats["checks"] != 30:
            raise ValueError("金标须包含 10 篇资料和 30 个检查点")
        _, checkpoint = self.demo()
        if not checkpoint.check or not checkpoint.check.values or checkpoint.check.route != "chat":
            raise ValueError("压缩实验样例须有可核对的会话信息")
        return self

    def _validate_case(self, case: Case) -> None:
        active = set(case.documents or self.documents)
        if (case.documents and len(active) != len(case.documents)) or not active <= self.documents.keys():
            raise ValueError(f"用例 {case.id} 的初始资料不存在或重复")
        seen = set()
        for turn in case.turns:
            if swap := turn.replace_before:
                next_doc = self.documents.get(swap.current)
                if (swap.previous not in active or not next_doc or swap.current in active
                        or next_doc.version != self.documents[swap.previous].version + 1):
                    raise ValueError(f"用例 {case.id} 的文档替换无效")
                active.remove(swap.previous)
                active.add(swap.current)
            if check := turn.check:
                if check.id in seen:
                    raise ValueError(f"用例 {case.id} 的检查点 ID 重复")
                seen.add(check.id)
                if check.route == "knowledge" and not (check.sources() or check.missing):
                    raise ValueError(f"用例 {case.id}/{check.id} 须标注证据或缺失信息")
                for source in check.sources():
                    if source.document not in active:
                        raise ValueError(f"用例 {case.id}/{check.id} 的引用不在有效版本")
                    doc = self.documents[source.document]
                    if source.section:
                        heading = f"\n## {source.section}\n"
                        _, marker, section = doc.text.partition(heading)
                        haystack = section.split("\n## ", 1)[0] if marker else ""
                    else:
                        haystack = doc.text
                    if source.text not in haystack:
                        raise ValueError(f"用例 {case.id}/{check.id} 的引用原文无法定位")

    def stats(self) -> dict[str, int]:
        checks = [turn.check for case in self.cases for turn in case.turns
                  if isinstance(turn, Turn) and turn.check]
        return {
            "documents": len(self.documents),
            "cases": len(self.cases),
            "checks": len(checks),
            "early_checks": sum(check.early for check in checks),
            "critical_checks": sum(check.critical for check in checks),
        }

    def demo(self) -> tuple[list[Turn], Turn]:
        for case in self.cases:
            if case.id == self.demo_case:
                for index, turn in enumerate(case.turns):
                    if turn.check and turn.check.id == self.demo_check and index:
                        return case.turns[:index], turn
        raise ValueError("没有可回放的压缩实验样例")


def load_golden(path: Path = golden_path) -> tuple[Golden, str]:
    raw = path.read_bytes()
    data = json.loads(raw)
    digest = sha256(raw)
    for document in data["documents"].values():
        name = document["file"]
        if Path(name).name != name or not name.endswith(".md"):
            raise ValueError("评测资料须为资料目录内的 Markdown 文件")
        content = (path.parent / "资料" / name).read_bytes()
        document["text"] = content.decode("utf-8")
        digest.update(content)
    return Golden.model_validate(data), digest.hexdigest()


@cache
def document_chunks(file: str, text: str) -> tuple[dict, ...]:
    from app.ai.rag.ingestion.parsing import parse_document

    return tuple({"file_name": file, "text": chunk.text, "page": chunk.page, "section": chunk.section}
                 for chunk in parse_document(file, text.encode("utf-8")).chunks)


def annotated_chunks(check: Check, docs: dict[str, Document]) -> list[dict]:
    chunks = []
    for source in check.sources():
        doc = docs[source.document]
        chunk = next((item for item in document_chunks(doc.file, doc.text)
                      if source.text in item["text"] and (not source.section or source.section == item["section"])), None)
        if chunk is None:
            raise ValueError(f"{doc.file} 的预期证据无法定位到一个片段")
        if chunk not in chunks:
            chunks.append(chunk)
    if len(chunks) > 3:
        raise ValueError(f"{check.id} 所需证据超出 3 个片段")
    return [{**chunk, "number": index} for index, chunk in enumerate(chunks, 1)]


def validate_corpus(golden: Golden) -> dict[str, dict]:
    counts = {}
    for doc in golden.documents.values():
        chunks = document_chunks(doc.file, doc.text)
        sections = [chunk for chunk in chunks if chunk["text"].startswith("## ")]
        body = [chunk["text"].partition("\n")[2] for chunk in sections]
        characters = sum(len(re.findall(r"[\u3400-\u9fff]", re.sub(r"\[[^\n]+?\]\([^\n]+?\)", "", item)))
                         for item in body)
        effective = sum(bool(re.search(r"[\u3400-\u9fff]", re.sub(r"\[[^\n]+?\]\([^\n]+?\)", "", item)))
                        for item in body)
        if characters <= 200 or effective < 6:
            raise ValueError(f"{doc.file} 正文或有效片段数不足")
        counts[doc.file] = {"characters": characters, "content_chunks": effective, "indexed_chunks": len(chunks)}
    for case in golden.cases:
        for turn in (*case.turns, *case.other_session):
            if turn.check:
                annotated_chunks(turn.check, golden.documents)
    return counts
