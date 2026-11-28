"""会话管理与单轮问答的请求参数。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

title_text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
question_text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24000)]
knowledge_id = Annotated[int, Field(strict=True, ge=0)]
compression_type = Literal["full", "recent", "rolling", "mem0", "llmlingua"]


class ConversationCreate(BaseModel):
    title: title_text | None = None
    compression_method: compression_type = "rolling"
    knowledge_base_ids: list[knowledge_id] | None = None

    @model_validator(mode="after")
    def validate_bindings(self):
        if "knowledge_base_ids" in self.model_fields_set:
            ids = self.knowledge_base_ids
            if not ids or len(set(ids)) != len(ids):
                raise ValueError("请选择至少一个知识库，且不能重复")
        return self


class ConversationUpdate(BaseModel):
    title: title_text | None = None
    archived: bool | None = None
    compression_method: compression_type | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        if self.title is None and self.archived is None and self.compression_method is None:
            raise ValueError("请提供会话名称、归档状态或压缩方式")
        return self


class AskParams(BaseModel):
    top_k: int = Field(default=3, ge=1, le=20)
    rewrite: bool = True
    trigger_tokens: int = Field(default=4000, ge=200, le=50000)
    target_tokens: int = Field(default=2000, ge=100, le=49999)
    keep_turns: int = Field(default=4, ge=1, le=12)

    @model_validator(mode="after")
    def validate_budget(self):
        if self.target_tokens >= self.trigger_tokens:
            raise ValueError("压缩目标须低于触发阈值")
        return self


class AskRequest(BaseModel):
    question: question_text
    params: AskParams = Field(default_factory=AskParams)
