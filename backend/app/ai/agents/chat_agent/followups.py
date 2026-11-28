"""为已经保存的回答生成后续提问。"""

import asyncio
import json
import re

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.llm.providers import dashscope as model
from app.ai.prompts.qa import compose_messages, followup_prompt
from app.core.exceptions.errors import BusinessError
from app.modules.conversation.service import followup_context
from app.shared.utils.json import encode_json


def _question_key(text: str) -> str:
    return re.sub(r"[\s。！？?!，,]+", "", text).casefold()


async def suggest_followups(db: AsyncSession, conversation_id: int, answer_id: int) -> list[str]:
    context = await followup_context(db, conversation_id, answer_id)
    if not context:
        return []
    try:
        messages = compose_messages(followup_prompt, [], encode_json(context))
        response = await asyncio.wait_for(model.complete(messages, purpose="followup"), timeout=10)
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", response.text.strip(), flags=re.IGNORECASE)
        proposed = json.loads(text)
    except (TimeoutError, BusinessError, ValueError):
        return []
    if not isinstance(proposed, list):
        return []

    seen = {_question_key(msg["content"]) for msg in context["messages"] if msg["role"] == "user"}
    result = []
    for item in proposed:
        if not isinstance(item, str):
            continue
        question = " ".join(item.split())
        key = _question_key(question)
        if not key or key in seen or len(question) > 56 or not question.endswith(("？", "?")):
            continue
        result.append(question)
        seen.add(key)
        if len(result) == 3:
            break
    return result
