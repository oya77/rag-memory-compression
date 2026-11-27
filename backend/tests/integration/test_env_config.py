"""核对根目录、后端旧配置和进程环境的读取优先级。"""

from app.core import config


def test_repository_env_precedes_legacy_env_but_keeps_process_values(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    backend.mkdir()
    monkeypatch.setattr(config, "root", backend)
    for name in ("DASHSCOPE_API_KEY", "RAG_CHAT_MODEL", "LOG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RAG_CHAT_MODEL", "process-model")
    (tmp_path / ".env").write_text("DASHSCOPE_API_KEY=repo-key\nRAG_CHAT_MODEL=root-model\n", encoding="utf-8")
    (backend / ".env").write_text("DASHSCOPE_API_KEY=legacy-key\nLOG_DIR=legacy-logs\n", encoding="utf-8")

    config.load_environment()

    assert config.provider_key() == "repo-key"
    assert config.chat_model() == "process-model"
    assert config.log_dir() == backend / "legacy-logs"
