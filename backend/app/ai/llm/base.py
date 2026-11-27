"""对话模型的完整响应与流式增量。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelResult:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class ModelDelta:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
