"""将测试存储与应用运行数据隔离。"""

import os

import pytest

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(scope="session", autouse=True)
def isolate_storage(tmp_path_factory):
    with pytest.MonkeyPatch.context() as env:
        path = tmp_path_factory.getbasetemp()
        env.setenv("RAG_DATA_DIR", str(path / "app-data"))
        env.setenv("LOG_DIR", str(path / "logs"))
        env.setenv("QDRANT_URL", "")
        yield
