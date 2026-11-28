"""管理会话，保存问答快照和滚动摘要。"""

from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.memory.short_term.history import HistoryMessage, MemoryState, count_history
from app.core.database.mixins import beijing
from app.core.database.repository import RecordRepository
from app.core.database.transaction import transactional
from app.core.exceptions.errors import BusinessError
from app.modules.conversation.models import Conversation, ConversationMemory, Message, QaRun
from app.modules.conversation.schemas import ConversationCreate, ConversationUpdate
from app.modules.conversation.usage import conversation_usage, sum_usage
from app.modules.knowledge import service as knowledge
from app.modules.knowledge.models import KnowledgeBase

active_asks: set[int] = set()


@dataclass(frozen=True)
class AskContext:
    conversation_id: int
    knowledge_base_id: int
    revision: int
    messages: tuple[HistoryMessage, ...]
    memory: MemoryState
    compression_method: str = "rolling"
    scope: Literal["conversation", "knowledge"] = "knowledge"
    knowledge_base_ids: tuple[int, ...] = ()


@asynccontextmanager
async def ask_guard(conversation_id: int):
    # 进程内及早拒绝重复请求。完成时还会检查数据库版本，覆盖多 worker 场景。
    if conversation_id in active_asks:
        raise BusinessError(409, "该会话正在回答上一条问题，请稍后再提问")
    active_asks.add(conversation_id)
    try:
        yield
    finally:
        active_asks.remove(conversation_id)


def _time(value: datetime) -> datetime:
    # SQLite 读回的时间缺少时区，共享时间字段存的是北京时间。
    return value.replace(tzinfo=beijing) if value.tzinfo is None else value


def _attached_libraries(row: Conversation) -> tuple[int, ...]:
    return tuple(row.knowledge_base_ids or [row.knowledge_base_id])


def _conversation_view(row: Conversation, *, ordinary: bool = False) -> dict:
    return {
        "id": row.id, "knowledge_base_id": None if ordinary else row.knowledge_base_id, "title": row.title,
        "knowledge_base_ids": [] if ordinary else list(_attached_libraries(row)),
        "scope": "conversation" if ordinary else "knowledge",
        "archived": row.archived, "created_at": _time(row.created_at), "updated_at": _time(row.updated_at),
        "compression_method": row.compression_method,
    }


def _message_view(row: Message, run: QaRun | None = None, *, citations: list[dict] | None = None) -> dict:
    return {
        "id": row.id, "role": row.role, "content": row.content, "created_at": _time(row.created_at),
        "citations": row.citations if citations is None else citations,
        "run": None if run is None else {
            "id": run.id, "params": run.params, "rewritten_question": run.rewritten_question,
            "trace": run.trace, "tokens": run.tokens,
        },
    }


async def _get_conversation(db: AsyncSession, conversation_id: int) -> Conversation:
    row = await RecordRepository(db, Conversation).get(conversation_id)
    if row is None:
        raise BusinessError(404, "会话不存在")
    return row


async def _get_libraries(db: AsyncSession, ids: tuple[int, ...], *, lock: bool = False) -> dict[int, KnowledgeBase]:
    rows = {}
    for start in range(0, len(ids), 500):
        available = (KnowledgeBase.id.in_(ids[start:start + 500]), KnowledgeBase.is_deleted.is_(False))
        if lock:
            # SQLite 没有行级锁，借用短写入使库归档和会话创建串行。
            query = (update(KnowledgeBase).where(*available).values(updated_at=KnowledgeBase.updated_at)
                     .returning(KnowledgeBase))
        else:
            query = select(KnowledgeBase).where(*available)
        rows.update((row.id, row) for row in await db.scalars(query))
    return rows


async def _validate_libraries(db: AsyncSession, ids: tuple[int, ...]) -> None:
    rows = await _get_libraries(db, ids, lock=True)
    for kb_id in ids:
        row = rows.get(kb_id)
        if row is None or knowledge.is_ordinary_base(row):
            raise BusinessError(404, "知识库不存在")
        if row.archived:
            raise BusinessError(409, "知识库已归档，请恢复后继续操作")


async def open_conversation_scope(
    db: AsyncSession, row: Conversation,
) -> tuple[Literal["conversation", "knowledge"], tuple[int, ...]]:
    """返回可问答的会话范围，排除已归档或移出的资料库。"""
    ids = _attached_libraries(row)
    rows = await _get_libraries(db, ids)
    primary = rows.get(row.knowledge_base_id)
    if primary is not None and knowledge.is_ordinary_base(primary):
        if primary.archived:
            raise BusinessError(409, "普通会话空间不可用")
        return "conversation", ()
    visible = [kb_id for kb_id in ids if kb_id in rows and not knowledge.is_ordinary_base(rows[kb_id])]
    if not visible:
        raise BusinessError(404, "知识库不存在")
    active = tuple(kb_id for kb_id in visible if not rows[kb_id].archived)
    if not active:
        raise BusinessError(409, "知识库已归档，请恢复后继续操作")
    return "knowledge", active


async def _get_memory(db: AsyncSession, conversation_id: int) -> ConversationMemory | None:
    memory = RecordRepository(db, ConversationMemory)
    return await db.scalar(memory.query(ConversationMemory.conversation_id == conversation_id))


def _memory_state(row: ConversationMemory | None) -> MemoryState:
    if row is None:
        return MemoryState()
    return MemoryState(
        summary=row.summary, covered_message_id=row.covered_message_id,
        before_tokens=row.before_tokens, after_tokens=row.after_tokens,
        retained_turns=row.retained_turns, compressions=row.compressions, history_tokens=row.history_tokens,
        summary_items=row.summary_items, mem0_records=row.mem0_records,
    )


def _memory_view(memory: dict) -> dict:
    return {key: value for key, value in memory.items() if key != "mem0_records"}


def _conversation_list_query(db: AsyncSession, archived: bool | None):
    query = RecordRepository(db, Conversation).query()
    if archived is not None:
        query = query.where(Conversation.archived.is_(archived))
    return query.order_by(Conversation.activity_at.desc(), Conversation.id.desc())


def _selects_library(kb_id):
    selected = func.json_each(Conversation.knowledge_base_ids).table_valued("value")
    return or_(Conversation.knowledge_base_id == kb_id, select(1).where(selected.c.value == kb_id).exists())


async def _list_conversations(db: AsyncSession, kb_id: int, archived: bool | None, *, ordinary: bool = False) -> list[dict]:
    scope = Conversation.knowledge_base_id == kb_id if ordinary else _selects_library(kb_id)
    query = _conversation_list_query(db, archived).where(scope)
    rows = await db.scalars(query)
    return [_conversation_view(row, ordinary=ordinary) for row in rows]


async def list_conversations(db: AsyncSession, kb_id: int, archived: bool | None = None) -> list[dict]:
    await knowledge.get_knowledge_base(db, kb_id)
    return await _list_conversations(db, kb_id, archived)


async def list_ordinary_conversations(db: AsyncSession, archived: bool | None = None) -> list[dict]:
    if not await knowledge.has_ordinary_base(db):
        return []
    return await _list_conversations(db, knowledge.ordinary_base_id, archived, ordinary=True)


async def list_visible_conversations(db: AsyncSession, archived: bool | None = None) -> list[dict]:
    # 保留已删除知识库的会话归属与历史引用。
    query = (_conversation_list_query(db, archived)
             .join(KnowledgeBase, Conversation.knowledge_base_id == KnowledgeBase.id)
             .add_columns(KnowledgeBase))
    rows = await db.execute(query)
    return [_conversation_view(row, ordinary=knowledge.is_ordinary_base(base)) for row, base in rows]


async def _create_conversation(db: AsyncSession, kb_id: int, payload: ConversationCreate, *, ordinary: bool = False) -> dict:
    row = await RecordRepository(db, Conversation).add(Conversation(
        knowledge_base_id=kb_id, title=payload.title or "新会话", auto_title=payload.title is None,
        knowledge_base_ids=payload.knowledge_base_ids, compression_method=payload.compression_method,
    ))
    db.add(ConversationMemory(conversation_id=row.id))
    return {**_conversation_view(row, ordinary=ordinary), "messages": [], "memory": _memory_view(asdict(MemoryState())),
            "token_usage": sum_usage(())}


@transactional(channel="qa")
async def create_conversation(db: AsyncSession, kb_id: int, payload: ConversationCreate) -> dict:
    if payload.knowledge_base_ids is not None and payload.knowledge_base_ids != [kb_id]:
        raise BusinessError(422, "知识库入口只支持绑定当前知识库")
    await _validate_libraries(db, (kb_id,))
    return await _create_conversation(db, kb_id, payload)


@transactional(channel="qa")
async def create_ordinary_conversation(db: AsyncSession, payload: ConversationCreate) -> dict:
    if ids := payload.knowledge_base_ids:
        await _validate_libraries(db, tuple(ids))
        return await _create_conversation(db, ids[0], payload)
    kb_id = await knowledge.ensure_ordinary_base(db)
    return await _create_conversation(db, kb_id, payload, ordinary=True)


async def get_conversation(db: AsyncSession, conversation_id: int) -> dict:
    row = await _get_conversation(db, conversation_id)
    memory = await _get_memory(db, conversation_id)
    result = await db.execute(
        select(Message, QaRun)
        .outerjoin(QaRun, (QaRun.message_id == Message.id) & QaRun.is_deleted.is_(False))
        .where(Message.conversation_id == row.id, Message.is_deleted.is_(False))
        .order_by(Message.id)
    )
    messages = result.all()
    snapshots = [citation for message, _ in messages for citation in message.citations]
    statuses = await knowledge.citation_statuses(db, snapshots) if snapshots else []
    offset = 0
    views = []
    for message, run in messages:
        end = offset + len(message.citations)
        views.append(_message_view(message, run, citations=statuses[offset:end]))
        offset = end
    ordinary = row.knowledge_base_id == knowledge.ordinary_base_id and await knowledge.has_ordinary_base(db)
    return {**_conversation_view(row, ordinary=ordinary), "messages": views,
            "memory": _memory_view(asdict(_memory_state(memory))),
            "token_usage": await conversation_usage(db, conversation_id, answers=(run.tokens for _, run in messages if run))}


@transactional(channel="qa")
async def update_conversation(db: AsyncSession, conversation_id: int, payload: ConversationUpdate) -> dict:
    # 在读旧方法和重建原话之前取得写事务，避免并发更新覆盖内存状态。
    row = await db.scalar(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.is_deleted.is_(False))
        .values(updated_at=Conversation.updated_at)
        .returning(Conversation)
    )
    if row is None:
        raise BusinessError(404, "会话不存在")
    await open_conversation_scope(db, row)

    switched = payload.compression_method is not None and row.compression_method != payload.compression_method
    if switched and conversation_id in active_asks:
        raise BusinessError(409, "会话正在回答或压缩，请稍后切换压缩方式")
    if switched or (payload.archived is not None and row.archived != payload.archived):
        row.revision += 1
    if payload.title is not None:
        row.title = payload.title
        row.auto_title = False
    if payload.archived is not None:
        row.archived = payload.archived
    if payload.title is not None or payload.archived is not None:
        row.updated_at = datetime.now(beijing)
    if switched:
        row.compression_method = payload.compression_method
        saved = await _get_memory(db, conversation_id)
        original = await _read_history(db, conversation_id)
        reset = MemoryState(compressions=saved.compressions if saved else 0, history_tokens=count_history(original, ""))
        _set_memory(db, conversation_id, saved, asdict(reset))
    await db.flush()
    return await get_conversation(db, conversation_id)


async def _read_history(db: AsyncSession, conversation_id: int, covered_id: int | None = None) -> tuple[HistoryMessage, ...]:
    query = select(Message.id, Message.role, Message.content).where(
        Message.conversation_id == conversation_id, Message.is_deleted.is_(False),
    )
    if covered_id is not None:
        query = query.where(Message.id > covered_id)
    rows = await db.execute(query.order_by(Message.id))
    return tuple(HistoryMessage(*message) for message in rows)


async def get_history_snapshot(db: AsyncSession, conversation_id: int) -> tuple[HistoryMessage, ...]:
    """复制已提交的完整原话，关闭事务后再执行独立实验。"""
    async with db.begin():
        row = await _get_conversation(db, conversation_id)
        return await _read_history(db, row.id)


async def followup_context(db: AsyncSession, conversation_id: int, answer_id: int) -> dict | None:
    async with db.begin():
        row = await _get_conversation(db, conversation_id)
        if row.archived:
            return None
        _, kb_ids = await open_conversation_scope(db, row)
        if not kb_ids:
            return None
        recent = (await db.execute(
            select(Message.id, Message.role, Message.content)
            .where(Message.conversation_id == row.id, Message.is_deleted.is_(False))
            .order_by(Message.id.desc())
            .limit(8)
        )).all()
        if not recent or recent[0].id != answer_id or recent[0].role != "assistant":
            return None
        topics = await knowledge.followup_topics(db, kb_ids)
        if not topics:
            return None
        return {
            "messages": [{"role": msg.role, "content": msg.content[:1600]} for msg in reversed(recent)],
            "knowledge_bases": topics,
        }


async def get_ask_context(
    db: AsyncSession, conversation_id: int, *, history_mode: str | None = None, compression_method: str | None = None,
) -> AskContext:
    # 只在读取时持有连接，模型调用期间不占用数据库事务。
    async with db.begin():
        row = await _get_conversation(db, conversation_id)
        if row.archived:
            raise BusinessError(409, "会话已归档，请恢复后继续提问")
        scope, ids = await open_conversation_scope(db, row)
        state = _memory_state(await _get_memory(db, row.id))
        method = compression_method or history_mode or row.compression_method
        switched = compression_method is not None and compression_method != row.compression_method
        messages = await _read_history(db, row.id, None if switched or method in {"full", "recent"} else state.covered_message_id)
        if switched:
            # 切换方式时基于完整原话重建，并保留已有压缩次数。
            state = MemoryState(compressions=state.compressions, history_tokens=count_history(messages, ""))
        return AskContext(row.id, row.knowledge_base_id, row.revision, messages, state, method, scope, ids)


async def _validate_sources(db: AsyncSession, context: AskContext, memory: MemoryState) -> None:
    if memory.summary_items == context.memory.summary_items and memory.mem0_records == context.memory.mem0_records:
        return
    items = [*(memory.summary_items or []), *(memory.mem0_records or [])]
    ids = {source for item in items for source in item["source_message_ids"]}
    if not ids:
        return
    # 分批校验以兼容 SQLite 的绑定参数限制。
    sources = sorted(ids)
    for start in range(0, len(sources), 500):
        batch = sources[start:start + 500]
        rows = (await db.execute(select(Message.id, Message.content).where(
            Message.conversation_id == context.conversation_id,
            Message.id.in_(batch), Message.id <= (memory.covered_message_id or 0), Message.is_deleted.is_(False),
        ))).all()
        originals = dict(rows)
        if set(originals) != set(batch):
            raise BusinessError(409, "压缩出处已变化，请重试本轮问答")
        if context.compression_method == "llmlingua":
            for item in items:
                references = item["source_message_ids"]
                if len(references) != 1:
                    raise BusinessError(409, "抽取片段必须对应一条原消息")
                source = references[0]
                if source in originals:
                    left, right = item.get("source_start"), item.get("source_end")
                    text = originals[source]
                    if (type(left) is not int or type(right) is not int or
                            not 0 <= left < right <= len(text) or text[left:right] != item["text"]):
                        raise BusinessError(409, "抽取片段与保存的原话不符")


def _set_memory(db: AsyncSession, conversation_id: int, saved: ConversationMemory | None, state: dict) -> None:
    if saved is None:
        db.add(ConversationMemory(conversation_id=conversation_id, **state))
    else:
        for name, value in state.items():
            setattr(saved, name, value)


@transactional(channel="qa")
async def save_answer(
    db: AsyncSession,
    context: AskContext,
    *,
    question: str,
    answer: str,
    citations: list[dict],
    params: dict,
    rewritten_question: str,
    trace: dict,
    tokens: dict,
    memory: MemoryState,
) -> dict:
    recent = tuple(message for message in context.messages if message.id > (memory.covered_message_id or 0))
    added = (HistoryMessage(0, "user", question), HistoryMessage(0, "assistant", answer))
    state = asdict(memory)
    state["history_tokens"] = count_history(recent + added, memory.summary)
    first_title = " ".join(question.split())[:32]
    row = await db.scalar(
        update(Conversation)
        .where(
            Conversation.id == context.conversation_id,
            Conversation.revision == context.revision,
            Conversation.archived.is_(False),
            Conversation.is_deleted.is_(False),
        )
        .values(
            revision=Conversation.revision + 1,
            title=case((Conversation.auto_title.is_(True), first_title), else_=Conversation.title),
            auto_title=False,
            activity_at=datetime.now(beijing),
        )
        .returning(Conversation)
    )
    if row is None:
        raise BusinessError(409, "会话在回答期间已更新，请重新提问")
    await open_conversation_scope(db, row)
    await _validate_sources(db, context, memory)

    user_message = Message(conversation_id=context.conversation_id, role="user", content=question)
    message = Message(conversation_id=context.conversation_id, role="assistant", content=answer, citations=citations)
    db.add_all((user_message, message))
    await db.flush()
    pipeline = trace.get("context", {}).get("pipeline")
    if pipeline is not None:
        pipeline["history_save"] = {
            "status": "done", "covered_message_id": state["covered_message_id"],
            "history_tokens": state["history_tokens"], "compressions": state["compressions"],
        }
    run = QaRun(
        message_id=message.id, params=params, rewritten_question=rewritten_question,
        trace=trace, tokens=tokens,
    )
    db.add(run)

    saved_memory = await _get_memory(db, context.conversation_id)
    _set_memory(db, context.conversation_id, saved_memory, state)
    await db.flush()
    current_citations = await knowledge.citation_statuses(db, citations) if citations else []
    return {
        "conversation_id": context.conversation_id,
        "user_message": _message_view(user_message),
        "message": _message_view(message, run, citations=current_citations),
        "memory": _memory_view(state),
        "token_usage": await conversation_usage(db, context.conversation_id),
    }
