"""验证持久日志、请求关联和敏感字段处理。"""

import logging
import re
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.logging import get_logger, setup_logging
from app.core.middleware.http import HttpAccessLogMiddleware


def _read_daily(directory):
    (path,) = directory.glob("*年*月*日.log")
    raw = path.read_text(encoding="utf-8")
    day = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S").strftime("%Y年%m月%d日")
    assert path.stem == day
    return raw


def test_access_log_persists_request_id_without_sensitive_input(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    setup_logging()
    setup_logging()
    app = FastAPI()
    app.add_middleware(HttpAccessLogMiddleware)

    @app.post("/probe")
    def probe(payload: dict):
        return {"ok": payload["password"] == "body-secret", "token": "response-secret"}

    with TestClient(app) as client:
        response = client.post(
            "/probe?token=query-secret",
            headers={"Authorization": "Bearer header-secret"},
            json={"password": "body-secret"},
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    raw = _read_daily(tmp_path / "http")
    (record,) = raw.splitlines()
    assert re.search(r" \| INFO     \| http \| http\.py:\d+ \| POST /probe 200 \d+\.\d{2}ms ", record)
    assert f"request_id={response.headers['X-Request-ID']}" in record
    assert f"request_bytes={len(response.request.content)}" in record
    assert f"response_bytes={len(response.content)}" in record
    for secret in ("query-secret", "header-secret", "body-secret", "response-secret"):
        assert secret not in raw


def test_errors_use_a_separate_log_and_redact_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    setup_logging()
    logger = get_logger("common")
    logger.info("应用准备就绪")
    try:
        raise RuntimeError("password=exception-secret")
    except RuntimeError:
        logger.bind(details={"resource_id": "asset-1", "auth": {"password": "nested-secret"}}).exception(
            "上游请求失败 Authorization: Bearer message-secret"
        )

    directory = tmp_path / "common"
    raw = _read_daily(directory)
    error_raw = (directory / "error.log").read_text(encoding="utf-8")
    assert re.search(r" \| INFO     \| common \| test_logging\.py:\d+ \| 应用准备就绪", raw)
    assert re.search(r" \| ERROR    \| common \| test_logging\.py:\d+ \| 上游请求失败", error_raw)
    assert "上游请求失败" not in raw
    assert "应用准备就绪" not in error_raw
    assert "asset-1" in error_raw
    assert "RuntimeError" in error_raw
    assert test_errors_use_a_separate_log_and_redact_secrets.__name__ in error_raw
    for secret in ("nested-secret", "message-secret", "exception-secret"):
        assert secret not in raw
        assert secret not in error_raw


def test_uvicorn_logs_use_common_channel_and_original_source(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    setup_logging()
    logging.getLogger("uvicorn.error").warning("服务日志级别检查")

    raw = _read_daily(tmp_path / "common")
    assert re.search(r" \| WARNING  \| common \| test_logging\.py:\d+ \| 服务日志级别检查", raw)


def test_ai_errors_stay_in_the_daily_log(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    setup_logging()
    get_logger("ai").error("模型请求失败")

    directory = tmp_path / "ai"
    raw = _read_daily(directory)
    assert re.search(r" \| ERROR    \| ai \| test_logging\.py:\d+ \| 模型请求失败", raw)
    assert not (directory / "error.log").exists()
