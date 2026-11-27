"""验证历史压缩的 API 合约、旧库升级和保存边界。"""

import json
import sqlite3

import pytest

from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import mem0_store
from app.ai.memory.short_term.history import summary_label
from app.ai.rag.retrieval import qdrant
from app.core.exceptions.errors import BusinessError
from app.main import create_app


root = "/api/v1"


def test_create_persists_compression_method_and_additive_memory_contract(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "压缩对照"}).json()["data"]["id"]
        url = f"{root}/knowledge-bases/{kb_id}/conversations"
        rolling = client.post(url, json={}).json()["data"]
        assert rolling["compression_method"] == "rolling"
        assert rolling["memory"]["summary_items"] is None
        assert client.post(url, json={"compression_method": "full"}).status_code == 422
        response = client.post(url, json={"compression_method": "mem0"})
        assert response.status_code == 201
        session_id = response.json()["data"]["id"]
        assert client.get(f"{root}/conversations/{session_id}").json()["data"]["compression_method"] == "mem0"


def test_ask_reports_unknown_provider_usage_instead_of_zero(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)

    async def stream(_messages):
        yield model.ModelDelta("收到")

    monkeypatch.setattr(model, "stream", stream)
    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "用量检查"}).json()["data"]["id"]
        session_id = client.post(f"{root}/knowledge-bases/{kb_id}/conversations").json()["data"]["id"]
        url = f"{root}/conversations/{session_id}"
        response = client.post(f"{url}/ask", json={"question": "你好"})
        assert "event: done" in response.text
        run = client.get(url).json()["data"]["messages"][-1]["run"]
        assert run["tokens"]["answer"]["input_tokens"] is None
        assert run["tokens"]["answer"]["output_tokens"] is None
        assert run["tokens"]["total_tokens"] is None
        assert run["tokens"]["summary"]["input_tokens"] == 0
        assert run["trace"]["context"]["compression_method"] == "rolling"


def _comparison_side(summary, messages):
    return {
        "summary": summary,
        "tokens": (len(summary_label + summary) if summary else 0) + sum(len(item["content"]) for item in messages),
        "message_ids": [item["id"] for item in messages],
    }


@pytest.mark.parametrize("method", ["rolling", "mem0"])
def test_compression_comparison_matches_model_input_and_survives_reopen(monkeypatch, tmp_path, method):
    database = tmp_path / "comparison.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{database.as_posix()}")
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")
    summaries = []
    recorded = []
    records = set()
    reply = "收到。"

    async def complete(_messages, *, purpose):
        assert purpose == "summary"
        if not summaries:
            raise BusinessError(502, "模拟压缩失败")
        return model.ModelResult(json.dumps({"items": [summaries.pop(0)]}, ensure_ascii=False), 30, 8)

    async def stream(messages):
        recorded.append(messages)
        yield model.ModelDelta(reply)

    async def put(scope, key, _text):
        new = (scope, key) not in records
        records.add((scope, key))
        return new

    async def recall(scope, keys, _question, *, limit=20):
        return [key for key in keys if (scope, key) in records][:limit]

    monkeypatch.setattr(model, "complete", complete)
    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(mem0_store, "put", put)
    monkeypatch.setattr(mem0_store, "recall", recall)
    params = {"trigger_tokens": 200, "target_tokens": 100, "keep_turns": 1}
    first_summary = "原始代号为蓝杉。"
    second_summary = "当前代号为白桦。"

    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "比较前后上下文"}).json()["data"]["id"]
        create = client.post(f"{root}/knowledge-bases/{kb_id}/conversations", json={"compression_method": method})
        url = f"{root}/conversations/{create.json()['data']['id']}"

        def ask(question):
            response = client.post(f"{url}/ask", json={"question": question, "params": params})
            assert response.status_code == 200
            events = []
            for record in response.text.strip().split("\n\n"):
                event, payload = record.split("\n", 1)
                events.append((event.removeprefix("event: "), json.loads(payload.removeprefix("data: "))))
            assert events[-1][0] == "done", response.text
            done = events[-1][1]
            step = next(data for kind, data in events if kind == "step" and data["step"] == "context"
                        and data["status"] != "running")
            return step, done, [done["user_message"], done["message"]]

        regular, _, oldest = ask(first_summary + "甲" * 185)
        assert "comparison" not in regular
        _, _, recent = ask("记下最近一轮完整对话。")
        summaries.append({"text": first_summary, "source_message_ids": [oldest[0]["id"]]})
        first, first_done, first_pair = ask("第一次读取上下文。")
        assert first["comparison"] == {"before": _comparison_side("", oldest + recent),
                                       "after": _comparison_side(first_summary, recent)}

        remaining = params["trigger_tokens"] - first_done["memory"]["history_tokens"] - len(second_summary) - len(reply)
        assert remaining > 0
        _, _, changed = ask(second_summary + "乙" * remaining)
        regular, _, latest = ask("这是压缩后应保留的近期原话。")
        assert regular["compression_status"] == "unchanged"
        assert "comparison" not in regular
        summaries.append({"text": second_summary, "source_message_ids": [changed[0]["id"]]})

        second, done, _ = ask("第二次读取上下文。")
        assert second["compression_status"] == "compressed"
        expected = {"before": _comparison_side(first_summary, recent + first_pair + changed + latest),
                    "after": _comparison_side(second_summary, latest)}
        assert second["comparison"] == expected
        assert done["message"]["run"]["trace"]["context"]["comparison"] == expected
        saved_id = done["message"]["id"]
        assert recorded[-1][1:-1] == [
            {"role": "user", "content": summary_label + second_summary},
            *[{"role": item["role"], "content": item["content"]} for item in latest],
        ]

        ask("丙" * 210)
        failed, failed_done, _ = ask("模拟摘要服务故障。")
        assert failed["compression_status"] == "fallback"
        assert "comparison" not in failed
        assert "comparison" not in failed_done["message"]["run"]["trace"]["context"]

    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    with TestClient(create_app()) as client:
        reopened = client.get(url).json()["data"]
        by_id = {message["id"]: message for message in reopened["messages"]}
        saved = by_id[saved_id]["run"]["trace"]["context"]["comparison"]
        assert saved == expected
        assert [by_id[item]["content"] for item in saved["before"]["message_ids"]] == [
            message["content"] for message in recent + first_pair + changed + latest
        ]


def test_legacy_database_receives_columns_on_repeated_startup(monkeypatch, tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute("create table conversations (id integer primary key)")
        connection.execute("create table conversation_memory (id integer primary key, summary text)")
        connection.execute("insert into conversations values (1)")
        connection.execute("insert into conversation_memory values (1, '旧摘要')")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{database.as_posix()}")
    for _ in range(2):
        monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
        with TestClient(create_app()) as client:
            assert client.get(f"{root}/health").status_code == 200
    with sqlite3.connect(database) as connection:
        assert connection.execute("select compression_method from conversations").fetchone() == ("rolling",)
        assert connection.execute("select summary, summary_items from conversation_memory").fetchone() == ("旧摘要", None)
