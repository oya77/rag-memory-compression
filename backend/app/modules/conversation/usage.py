"""汇总已保存的生成模型用量，并标识服务端未返回的部分。"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.conversation.compression_models import CompressionRun
from app.modules.conversation.models import Message, QaRun


def _reported(value) -> bool:
    return type(value) is int and value >= 0


def sum_usage(runs: Iterable[dict]) -> dict:
    result = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "unknown_runs": 0}
    for tokens in runs:
        known = {}
        incomplete = False
        for key in ("input_tokens", "output_tokens"):
            total = tokens.get(key)
            if not _reported(total):
                incomplete = True
                total = sum(stage[key] for name in ("summary", "route", "answer")
                            if isinstance(stage := tokens.get(name), dict) and _reported(stage.get(key)))
            known[key] = total
            result[key] += total
        total = tokens.get("total_tokens")
        result["total_tokens"] += total if _reported(total) else sum(known.values())
        result["unknown_runs"] += int(incomplete)
    return result


async def conversation_usage(db: AsyncSession, conversation_id: int, *, answers: Iterable[dict] | None = None) -> dict:
    if answers is None:
        answers = await db.scalars(
            select(QaRun.tokens).join(Message, QaRun.message_id == Message.id)
            .where(Message.conversation_id == conversation_id, Message.is_deleted.is_(False), QaRun.is_deleted.is_(False))
        )
    manual = await db.scalars(
        select(CompressionRun.tokens)
        .where(CompressionRun.conversation_id == conversation_id, CompressionRun.is_deleted.is_(False))
    )
    return sum_usage((*answers, *manual))
