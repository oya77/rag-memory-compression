"""声明单次实验的数据源、策略和共同参数。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.conversation.schemas import AskParams, question_text

Method = Literal["full", "recent", "rolling", "mem0", "llmlingua"]
Source = Literal["demo", "conversation"]
methods: tuple[Method, ...] = ("full", "recent", "rolling", "mem0", "llmlingua")
defaults = AskParams()


class ExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source = "demo"
    conversation_id: Annotated[int, Field(gt=0)] | None = None
    question: question_text | None = None
    methods: list[Method] = Field(default_factory=lambda: list(methods), min_length=1, max_length=len(methods))
    trigger_tokens: int = Field(default=defaults.trigger_tokens, ge=200, le=50000)
    target_tokens: int = Field(default=defaults.target_tokens, ge=100, le=49999)
    keep_turns: int = Field(default=defaults.keep_turns, ge=1, le=12)

    @model_validator(mode="after")
    def validate_experiment(self):
        if self.source == "conversation" and (self.conversation_id is None or self.question is None):
            raise ValueError("当前会话实验需要会话和问题")
        if self.source == "demo" and self.conversation_id is not None:
            raise ValueError("固定样例不接收会话 ID")
        if self.target_tokens >= self.trigger_tokens:
            raise ValueError("压缩目标须低于触发阈值")
        if len(set(self.methods)) != len(self.methods):
            raise ValueError("同一压缩方式只能选择一次")
        return self
