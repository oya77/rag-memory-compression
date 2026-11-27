"""通过 LangChain 调用百炼模型，统一正文和 token 用量。"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache

import tiktoken
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from openai import OpenAIError

from app.core import config
from app.core.exceptions.errors import BusinessError


@dataclass(frozen=True)
class ModelResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ModelDelta:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


@lru_cache(maxsize=1)
def _tokenizer():
    return tiktoken.get_encoding(config.tokenizer_name())


def token_count(text: str) -> int:
    """用固定 tokenizer 计算切片和历史预算的估算值。"""
    return len(_tokenizer().encode(text, disallowed_special=()))


def token_tail(text: str, max_tokens: int) -> str:
    """取预算内的文本末尾，省略切断的 UTF-8 字符。"""
    if max_tokens <= 0:
        return ""
    enc = _tokenizer()
    tokens = enc.encode(text, disallowed_special=())
    if len(tokens) <= max_tokens:
        return text
    tail = enc.decode(tokens[-max_tokens:], errors="ignore")
    while tail and token_count(tail) > max_tokens:
        tail = tail[1:]
    return tail


def embedding_model() -> str:
    return config.embedding_model()


def _key() -> str:
    key = config.provider_key()
    if not key:
        raise BusinessError(503, "缺少百炼 API Key，请检查后端配置")
    return key


@lru_cache(maxsize=2)
def _chat(model: str) -> ChatOpenAI:
    return ChatOpenAI(
        model=model, api_key=_key(), base_url=config.provider_base_url(),
        temperature=0, timeout=75, max_retries=1, stream_usage=True,
    )


@lru_cache(maxsize=1)
def _embeddings() -> OpenAIEmbeddings:
    return OpenAIEmbeddings(
        model=embedding_model(), api_key=_key(), base_url=config.provider_base_url(),
        dimensions=config.embedding_dimensions(), chunk_size=10,
        check_embedding_ctx_length=False, request_timeout=60, max_retries=1,
    )


def _text(content: str | list) -> str:
    if isinstance(content, str):
        return content
    return "".join(part for part in (
        block if isinstance(block, str) else block.get("text") for block in content
        if isinstance(block, (str, dict))
    ) if isinstance(part, str))


async def complete(messages: list[dict[str, str]], *, purpose: str = "answer") -> ModelResult:
    """生成摘要、检索词或完整回答。"""
    model = config.chat_model() if purpose == "answer" else config.auxiliary_model()
    try:
        result = await _chat(model).ainvoke(messages)
    except OpenAIError as exc:
        raise BusinessError(502, "百炼对话模型调用失败") from exc
    usage = result.usage_metadata or {}
    return ModelResult(_text(result.content), usage.get("input_tokens", 0), usage.get("output_tokens", 0))


async def stream(messages: list[dict[str, str]]) -> AsyncIterator[ModelDelta]:
    """逐段返回正文，供应商返回用量时一并传递。"""
    try:
        async for part in _chat(config.chat_model()).astream(messages):
            usage = part.usage_metadata or {}
            yield ModelDelta(_text(part.content), usage.get("input_tokens", 0), usage.get("output_tokens", 0))
    except OpenAIError as exc:
        raise BusinessError(502, "百炼流式问答中断") from exc


async def embed(texts: list[str]) -> list[list[float]]:
    """为每条文本生成对应的向量，空输入直接返回。"""
    if not texts:
        return []
    try:
        vectors = await _embeddings().aembed_documents(texts)
    except OpenAIError as exc:
        raise BusinessError(502, "百炼向量模型调用失败") from exc
    if len(vectors) != len(texts) or any(len(vector) != config.embedding_dimensions() for vector in vectors):
        raise BusinessError(502, "百炼返回的向量数量或维度不符")
    return vectors
