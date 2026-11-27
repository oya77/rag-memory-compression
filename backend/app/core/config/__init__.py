"""配置读取：加载 .env，每次调用现读环境变量。"""

import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

root = Path(__file__).resolve().parents[3]


def load_environment() -> None:
    """依次使用进程环境、仓库根配置和后端旧配置。"""
    load_dotenv(root.parent / ".env", override=False)
    load_dotenv(root / ".env", override=False)


def get(name: str, default: str | None = None) -> str | None:
    """生命周期：调用。每次读取，不把结果存成模块常量。"""
    return os.getenv(name, default)


def data_dir() -> Path:
    """生命周期：调用。应用数据与工作目录分离。"""
    path = Path(get("RAG_DATA_DIR") or "data")
    return (root / path).resolve()


def log_dir() -> Path:
    """日志目录相对后端根目录解析。"""
    return (root / (get("LOG_DIR") or "logs")).resolve()


def provider_key() -> str:
    """生命周期：调用。外部配置文件只读取百炼密钥字段。"""
    key = (get("DASHSCOPE_API_KEY") or "").strip()
    if key:
        return key
    path = Path(get("RAG_PROVIDER_ENV") or "C:/ProgramData/FastAPIProject/.env")
    if not path.is_file():
        return ""
    return (dotenv_values(path, interpolate=False).get("DASHSCOPE_API_KEY") or "").strip()


def provider_base_url() -> str:
    """生命周期：调用。适配器在创建客户端时读取。"""
    return get("DASHSCOPE_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1"


def chat_model() -> str:
    """生命周期：调用。回复模型可通过环境配置指定。"""
    return get("RAG_CHAT_MODEL") or "qwen-plus"


def auxiliary_model() -> str:
    """生命周期：调用。摘要与追问改写默认使用回复模型。"""
    return get("RAG_AUXILIARY_MODEL") or chat_model()


def embedding_model() -> str:
    """生命周期：调用。更换向量模型时需重建索引。"""
    return get("RAG_EMBEDDING_MODEL") or "text-embedding-v4"


def embedding_dimensions() -> int:
    """生命周期：调用。默认采用百炼模型的 1024 维配置。"""
    return int(get("RAG_EMBEDDING_DIMENSIONS") or "1024")


def tokenizer_name() -> str:
    """生命周期：启动。返回固定的本地 token 估算器。"""
    return "cl100k_base"


def allowed_origins() -> list[str]:
    """生命周期：启动。读取允许的前端源。"""
    value = get("RAG_CORS_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
    return [item.strip() for item in value.split(",") if item.strip()]


load_environment()
