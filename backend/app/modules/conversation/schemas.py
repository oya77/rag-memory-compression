"""会话管理与单轮问答的请求参数。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

title_text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
question_text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24000)]


class ConversationCreate(BaseModel):
    title: title_text | None = None
    compression_method: Literal["rolling", "mem0"] = "rolling"


class ConversationUpdate(BaseModel):
    title: title_text | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        if self.title is None and self.archived is None:
            raise ValueError("请提供会话名称或归档状态")
        return self


class AskParams(BaseModel):
    top_k: int = Field(default=5, ge=1, le=20)
    rewrite: bool = True
    trigger_tokens: int = Field(default=6000, ge=200, le=50000)
    target_tokens: int = Field(default=3000, ge=100, le=49999)
    keep_turns: int = Field(default=4, ge=1, le=12)

    @model_validator(mode="after")
    def validate_budget(self):
        if self.target_tokens >= self.trigger_tokens:
            raise ValueError("压缩目标须低于触发阈值")
        return self


class AskRequest(BaseModel):
    question: question_text
    params: AskParams = Field(default_factory=AskParams)
