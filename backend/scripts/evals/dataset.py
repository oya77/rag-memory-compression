"""加载固定金标、展开长会话并核对预期证据。"""

from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

golden_path = Path(__file__).resolve().parents[2] / "data" / "datasets" / "golden.json"
padding_repeats = 7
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
    accept: Annotated[list[nonempty], Field(min_length=1)]
    reject: list[nonempty] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)


class Check(FixtureModel):
    id: label
    route: Literal["chat", "knowledge"]
    values: list[ExpectedValue] = Field(default_factory=list)
    missing: list[nonempty] = Field(default_factory=list)
    contains: list[nonempty] = Field(default_factory=list)
    forbidden: list[nonempty] = Field(default_factory=list)
    early: bool = False
    critical: bool = False

    @model_validator(mode="after")
    def has_expectation(self):
        if not (self.values or self.missing or self.contains):
            raise ValueError("检查点必须声明答案预期")
        keys = [value.key for value in self.values]
        if len(set(keys)) != len(keys):
            raise ValueError("检查点的答案字段必须唯一")
        return self


class Replacement(FixtureModel):
    previous: label = Field(alias="from")
    current: label = Field(alias="to")


class Turn(FixtureModel):
    user: Annotated[str, Field(min_length=1, max_length=24000)]
    assistant: nonempty
    check: Check | None = None
    restart_before: bool = False
    replace_before: Replacement | None = None


class Padding(FixtureModel):
    padding: Annotated[int, Field(ge=1, le=20)]


class Case(FixtureModel):
    id: label
    title: nonempty
    turns: Annotated[list[Turn | Padding], Field(min_length=1)]
    documents: list[label] = Field(default_factory=list)
    other_session: list[Turn | Padding] = Field(default_factory=list)
    min_compressions: Annotated[int, Field(ge=0)] = 0


class Golden(FixtureModel):
    version: Literal[1]
    padding_text: nonempty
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
        if stats["checks"] < 30 or stats["early_checks"] < 10:
            raise ValueError("金标须有至少 30 个检查点，且至少 10 个为早期记忆检查点")
        if max(case.min_compressions for case in self.cases) < 2:
            raise ValueError("金标须声明至少一个经过两次压缩的长会话")
        return self

    def _validate_case(self, case: Case) -> None:
        active = set(case.documents)
        if len(active) != len(case.documents) or not active <= self.documents.keys():
            raise ValueError(f"用例 {case.id} 的初始资料不存在或重复")
        seen = set()
        for turn in case.turns:
            if isinstance(turn, Padding):
                continue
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
                for source in (source for value in check.values for source in value.sources):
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
            "cases": len(self.cases),
            "checks": len(checks),
            "early_checks": sum(check.early for check in checks),
            "critical_checks": sum(check.critical for check in checks),
        }


def load_golden(path: Path = golden_path) -> tuple[Golden, str]:
    raw = path.read_bytes()
    return Golden.model_validate_json(raw), sha256(raw).hexdigest()


def expand(items: list[Turn | Padding], text: str) -> list[Turn]:
    result = []
    for item in items:
        if isinstance(item, Turn):
            result.append(item)
            continue
        body = "\n".join([text] * padding_repeats)
        for _ in range(item.padding):
            index = len(result) + 1
            result.append(Turn(
                user=f"校对练习第 {index} 篇。请仅回复「已校对」，不用总结。\n\n{body}",
                assistant="已校对。",
            ))
    return result
