"""会话与每轮问答的 SQLite 持久化模型。"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database.base import BaseRecord
from app.core.database.mixins import beijing


class Conversation(BaseRecord):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_kb_activity", "knowledge_base_id", "activity_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    knowledge_base_id: Mapped[int] = mapped_column(ForeignKey("knowledge_bases.id"))
    knowledge_base_ids: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True))
    title: Mapped[str] = mapped_column(String(120))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_title: Mapped[bool] = mapped_column(Boolean, default=True)
    compression_method: Mapped[str] = mapped_column(String(16), default="rolling", server_default="rolling")
    activity_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(beijing))
    revision: Mapped[int] = mapped_column(default=0)


class Message(BaseRecord):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role in ('user', 'assistant')", name="ck_messages_role"),
        Index("ix_messages_conversation_id_id", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict]] = mapped_column(JSON, default=list)


class ConversationMemory(BaseRecord):
    __tablename__ = "conversation_memory"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), unique=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_items: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True))
    mem0_records: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True))
    covered_message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    before_tokens: Mapped[int] = mapped_column(default=0)
    after_tokens: Mapped[int] = mapped_column(default=0)
    retained_turns: Mapped[int] = mapped_column(default=0)
    compressions: Mapped[int] = mapped_column(default=0)
    history_tokens: Mapped[int] = mapped_column(default=0)


class QaRun(BaseRecord):
    __tablename__ = "qa_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), unique=True)
    params: Mapped[dict] = mapped_column(JSON)
    rewritten_question: Mapped[str] = mapped_column(Text)
    trace: Mapped[dict] = mapped_column(JSON)
    tokens: Mapped[dict] = mapped_column(JSON)
