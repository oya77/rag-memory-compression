"""验证历史压缩的 API 合约、旧库升级和保存边界。"""

import asyncio
import json
import sqlite3

import pytest

from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.ai.agents.chat_agent.service import ask_events
from app.ai.llm.providers import dashscope as model
from app.ai.memory.long_term import mem0_store
from app.ai.memory.short_term.history import HistoryMessage, MemoryState, summary_label
from app.ai.rag.retrieval import qdrant
from app.core.exceptions.errors import BusinessError
from app.main import create_app
from app.modules.conversation import service as conversation_service
from app.modules.conversation.schemas import AskParams, AskRequest


root = "/api/v1"
history_steps = ("history_check", "history_split", "history_compress", "history_assemble", "history_save")


def _event_parts(record):
    name, payload = record.strip().split("\n", 1)
    return name.removeprefix("event: "), json.loads(payload.removeprefix("data: "))


def _terminal_steps(events):
    return {data["step"]: data for kind, data in events if kind == "step" and data["step"] in history_steps
            and data["status"] != "running"}


def _assert_pipeline(events, done, statuses):
    steps = _terminal_steps(events)
    assert tuple(steps) == history_steps
    assert [stage["status"] for stage in steps.values()] == statuses
    pipeline = done["message"]["run"]["trace"]["context"]["pipeline"]
    assert set(pipeline) == set(history_steps)
    for name, stage in steps.items():
        for key, value in stage.items():
            if key == "step" or name == "history_save" and key == "elapsed_ms":
                continue
            assert pipeline[name][key] == value
    assert events[-2] == ("step", steps["history_save"])
    assert events[-1][0] == "done"
    return steps


def test_create_persists_compression_method_and_additive_memory_contract(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    with TestClient(create_app()) as client:
        kb_id = client.post(f"{root}/knowledge-bases", json={"name": "压缩对照"}).json()["data"]["id"]
        url = f"{root}/knowledge-bases/{kb_id}/conversations"
        rolling = client.post(url, json={}).json()["data"]
        assert rolling["compression_method"] == "rolling"
        assert rolling["memory"]["summary_items"] is None
        assert client.post(url, json={"compression_method": "unknown"}).status_code == 422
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


def test_compression_progress_is_emitted_before_summary_provider_finishes(monkeypatch):
    monkeypatch.setattr(model, "token_count", len)
    monkeypatch.setattr(model, "token_tail", lambda text, size: text[-size:] if size > 0 else "")

    async def scenario():
        release = asyncio.Event()

        async def complete(_messages, *, purpose):
            assert purpose == "summary"
            await release.wait()
            return model.ModelResult('{"items":[{"text":"早期代号：蓝杉","source_message_ids":[1]}]}', 30, 8)

        monkeypatch.setattr(model, "complete", complete)
        context = conversation_service.AskContext(1, 1, 0, (
            HistoryMessage(1, "user", "早期代号：蓝杉。" + "甲" * 200),
            HistoryMessage(2, "assistant", "收到。"),
        ), MemoryState())
        request = AskRequest(question="代号？", params=AskParams(trigger_tokens=200, target_tokens=100))
        events = ask_events(None, context, request)
        try:
            while True:
                kind, event = _event_parts(await asyncio.wait_for(anext(events), timeout=2))
                if kind == "step" and event.get("step") == "history_compress" and event.get("status") == "running":
                    break
            release.set()
            while True:
                kind, event = _event_parts(await asyncio.wait_for(anext(events), timeout=2))
                if kind == "step" and event.get("step") == "history_assemble" and event.get("status") == "done":
                    break
        finally:
            release.set()
            await events.aclose()

    asyncio.run(scenario())


def test_history_save_failure_reports_error_without_persisting_a_turn(monkeypatch):
    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    monkeypatch.setattr(model, "token_count", len)

    async def stream(_messages):
        yield model.ModelDelta("收到。")

    async def fail_to_save(*args, **kwargs):
        raise BusinessError(409, "会话在回答期间已更新")

    monkeypatch.setattr(model, "stream", stream)
    monkeypatch.setattr(conversation_service, "save_answer", fail_to_save)
    with TestClient(create_app()) as client:
        kb = client.post(f"{root}/knowledge-bases", json={"name": "保存失败回归"}).json()["data"]["id"]
        session = client.post(f"{root}/knowledge-bases/{kb}/conversations").json()["data"]["id"]
        url = f"{root}/conversations/{session}"
        response = client.post(f"{url}/ask", json={"question": "你好"})
        events = [_event_parts(record) for record in response.text.strip().split("\n\n")]
        save_states = [data["status"] for kind, data in events if kind == "step" and data["step"] == "history_save"]

        assert save_states == ["running", "error"]
        assert events[-1] == ("error", {"message": "会话在回答期间已更新", "code": 409})
        assert all(name != "done" for name, _ in events)
        assert client.get(url).json()["data"]["messages"] == []


def _comparison_side(summary, messages, items=None):
    return {
        "summary": summary,
        "summary_items": items,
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
            events = [_event_parts(record) for record in response.text.strip().split("\n\n")]
            assert events[-1][0] == "done", response.text
            done = events[-1][1]
            step = next(data for kind, data in events if kind == "step" and data["step"] == "context"
                        and data["status"] != "running")
            statuses = {
                "unchanged": ["done", "skipped", "skipped", "done", "done"],
                "compressed": ["done", "done", "done", "done", "done"],
                "fallback": ["done", "done", "fallback", "fallback", "done"],
            }[step["compression_status"]]
            stages = _assert_pipeline(events, done, statuses)
            return step, done, [done["user_message"], done["message"]], stages

        regular, _, oldest, stages = ask(first_summary + "甲" * 185)
        assert "comparison" not in regular
        assert stages["history_check"]["should_compress"] is False
        assert stages["history_assemble"]["retained_message_ids"] == []
        _, _, recent, _ = ask("记下最近一轮完整对话。")
        first_item = {"text": first_summary, "source_message_ids": [oldest[0]["id"]]}
        summaries.append(first_item)
        first, first_done, first_pair, _ = ask("第一次读取上下文。")
        initial_items = [] if method == "mem0" else None
        assert first["comparison"] == {"before": _comparison_side("", oldest + recent, initial_items),
                                       "after": _comparison_side(first_summary, recent, [first_item])}
        assert first_done["memory"]["summary_items"] == [first_item]

        remaining = params["trigger_tokens"] - first_done["memory"]["history_tokens"] - len(second_summary) - len(reply)
        assert remaining > 0
        _, _, changed, _ = ask(second_summary + "乙" * remaining)
        regular, _, latest, _ = ask("这是压缩后应保留的近期原话。")
        assert regular["compression_status"] == "unchanged"
        assert "comparison" not in regular
        second_item = {"text": second_summary, "source_message_ids": [changed[0]["id"]]}
        summaries.append(second_item)

        second, done, _, stages = ask("第二次读取上下文。")
        assert second["compression_status"] == "compressed"
        expected = {"before": _comparison_side(first_summary, recent + first_pair + changed + latest, [first_item]),
                    "after": _comparison_side(second_summary, latest, [second_item])}
        assert second["comparison"] == expected
        saved_trace = done["message"]["run"]["trace"]["context"]
        assert saved_trace["comparison"] == expected
        assert done["memory"]["summary_items"] == [second_item]
        saved_id = done["message"]["id"]
        check, split, compress, assemble, save = (stages[name] for name in history_steps)
        assert check["should_compress"] and check["history_tokens"] == expected["before"]["tokens"]
        assert (check["trigger_tokens"], check["target_tokens"]) == (200, 100)
        assert split["retained_message_ids"] == expected["after"]["message_ids"]
        assert split["evicted_message_ids"] == [message["id"] for message in recent + first_pair + changed]
        assert compress["compression_method"] == method
        assert compress["covered_message_id"] == changed[-1]["id"]
        assert compress["summary_items_count"] == 1
        assert assemble["retained_message_ids"] == expected["after"]["message_ids"]
        assert assemble["history_tokens"] == expected["after"]["tokens"]
        assert assemble["has_summary"] is True
        assert save["history_tokens"] == done["memory"]["history_tokens"]
        assert save["covered_message_id"] == changed[-1]["id"]
        assert save["compressions"] == 2
        assert recorded[-1][1:-1] == [
            {"role": "user", "content": summary_label + second_summary},
            *[{"role": item["role"], "content": item["content"]} for item in latest],
        ]

        ask("丙" * 210)
        failed, failed_done, _, stages = ask("模拟摘要服务故障。")
        assert failed["compression_status"] == "fallback"
        assert "comparison" not in failed
        assert "comparison" not in failed_done["message"]["run"]["trace"]["context"]
        assert failed_done["memory"]["summary_items"] == [second_item]
        assert stages["history_save"]["compressions"] == 2
        assert stages["history_assemble"]["history_tokens"] == sum(len(item["content"]) for item in recorded[-1][1:-1])

    monkeypatch.setattr(qdrant, "_client", AsyncQdrantClient(location=":memory:"))
    with TestClient(create_app()) as client:
        reopened = client.get(url).json()["data"]
        by_id = {message["id"]: message for message in reopened["messages"]}
        reloaded_trace = by_id[saved_id]["run"]["trace"]["context"]
        saved = reloaded_trace["comparison"]
        assert saved == expected
        assert reloaded_trace["pipeline"] == saved_trace["pipeline"]
        assert reopened["memory"]["summary_items"] == [second_item]
        earlier_trace = by_id[first_done["message"]["id"]]["run"]["trace"]["context"]
        assert earlier_trace["comparison"]["after"]["summary_items"] == [first_item]
        assert saved["before"]["summary_items"] == [first_item]
        assert by_id[first_item["source_message_ids"][0]]["content"] == oldest[0]["content"]
        assert by_id[second_item["source_message_ids"][0]]["content"] == changed[0]["content"]
        assert [by_id[item]["content"] for item in saved["before"]["message_ids"]] == [
            message["content"] for message in recent + first_pair + changed + latest
        ]
        assert [by_id[item]["content"] for item in saved["after"]["message_ids"]] == [
            message["content"] for message in latest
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
