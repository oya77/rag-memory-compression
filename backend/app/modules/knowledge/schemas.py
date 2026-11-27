"""知识库接口和文档传输结构。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, model_validator

from app.core.database.mixins import beijing


def _with_timezone(value: datetime) -> datetime:
    # SQLite 读回的时间缺少时区，时间字段按北京时间生成。
    return value.replace(tzinfo=beijing) if value.tzinfo is None else value


name_text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
description_text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
record_time = Annotated[datetime, AfterValidator(_with_timezone)]
index_status = Literal["processing", "ready", "failed"]
index_stage = Literal["queued", "parsing", "embedding", "indexing", "complete"]
file_type = Literal["txt", "markdown", "pdf"]


class KnowledgeBaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: name_text
    description: description_text = ""


class KnowledgeBasePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: name_text | None = None
    description: description_text | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def check_nulls(self):
        for field in self.model_fields_set & {"name", "archived"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} 不能为空")
        return self


class KnowledgeBaseView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    archived: bool
    created_at: record_time
    updated_at: record_time


class VersionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    number: int
    filename: str
    file_type: file_type
    byte_size: int
    status: index_status
    stage: index_stage
    error_message: str | None
    chunk_count: int
    embedding_model: str | None
    created_at: record_time
    updated_at: record_time


class DocumentView(BaseModel):
    id: int
    kb_id: int
    filename: str
    file_type: file_type
    created_at: record_time
    updated_at: record_time
    status: index_status
    current_version: VersionView | None
    latest_version: VersionView


class DocumentDetail(DocumentView):
    preview: str
    chunks: list[dict]
    max_chunk_tokens: int
    chunk_overlap_tokens: int


@dataclass(frozen=True)
class FileInput:
    filename: str
    content: bytes


class UploadRejection(BaseModel):
    filename: str
    status_code: int
    message: str


class UploadResult(BaseModel):
    items: list[DocumentView]
    rejected: list[UploadRejection]
