"""创建并缓存模型客户端。"""

from functools import lru_cache

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.core import config
from app.core.exceptions.errors import BusinessError


def _key() -> str:
    key = config.provider_key()
    if not key:
        raise BusinessError(503, "缺少百炼 API Key，请检查后端配置")
    return key


@lru_cache(maxsize=2)
def chat_client(model: str) -> ChatOpenAI:
    return ChatOpenAI(
        model=model, api_key=_key(), base_url=config.provider_base_url(),
        temperature=0, timeout=75, max_retries=1, stream_usage=True,
    )


@lru_cache(maxsize=1)
def embedding_client() -> OpenAIEmbeddings:
    return OpenAIEmbeddings(
        model=config.embedding_model(), api_key=_key(), base_url=config.provider_base_url(),
        dimensions=config.embedding_dimensions(), chunk_size=10,
        check_embedding_ctx_length=False, request_timeout=60, max_retries=1,
    )
