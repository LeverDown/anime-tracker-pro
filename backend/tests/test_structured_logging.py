import ast
import asyncio
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import core.logging as app_logging
    import core.worker as worker_mod
    import main


BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_no_print_calls_remain_in_backend_modules():
    targets = [
        BACKEND_DIR / "main.py",
        BACKEND_DIR / "anilist.py",
        BACKEND_DIR / "core" / "worker.py",
        BACKEND_DIR / "core" / "metadata_engine.py",
        BACKEND_DIR / "database.py",
    ]
    found = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "print":
                found.append((path.name, node.lineno))
    assert found == []


def test_json_log_formatter_correlates_ids_and_redacts_secrets_and_pii():
    formatter = app_logging.JsonLogFormatter()
    tok_req = app_logging.bind_request_id("req-corr-999")
    tok_job = app_logging.bind_job_id("job-corr-888")
    try:
        record = logging.LogRecord(
            name="test.logger",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg=(
                "Connect postgresql://dbuser:SuperPass123@db:5432/app failed "
                "Authorization=Bearer myTopSecretTok for alice@example.com "
                "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.abcdefghijklmno "
                "actor=%s"
            ),
            args=(app_logging.redact_identifier("SecretAlice"),),
            exc_info=None,
        )
        record.password = "PlainPasswordValue!"
        rendered = formatter.format(record)
    finally:
        app_logging.reset_job_id(tok_job)
        app_logging.reset_request_id(tok_req)

    parsed = json.loads(rendered)
    assert parsed["level"] == "WARNING"
    assert parsed["logger"] == "test.logger"
    assert parsed["request_id"] == "req-corr-999"
    assert parsed["job_id"] == "job-corr-888"
    assert parsed["password"] == "[REDACTED]"

    msg = parsed["message"]
    assert "SuperPass123" not in msg
    assert "myTopSecretTok" not in msg
    assert "eyJhbGciOiJIUzI1NiJ9" not in msg
    assert "alice@example.com" not in msg
    assert "SecretAlice" not in msg
    assert "user:" in msg


def test_http_requests_emit_json_logs_with_request_id_and_redact_sensitive_inputs():
    captured_records = []
    formatter = app_logging.JsonLogFormatter()

    class _CaptureHandler(logging.Handler):
        def emit(self, record):
            captured_records.append(json.loads(formatter.format(record)))

    cap_handler = _CaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(cap_handler)
    client = TestClient(main.app)

    try:
        with patch.object(main.db, "login_user", return_value=(False, False, None)), \
             patch.object(main.cache, "get_sync", return_value=None), \
             patch.object(main.cache, "set_sync", return_value=True), \
             patch.object(main.limiter, "enabled", False):
            r = client.post(
                "/api/auth/login",
                json={"username": "SensitiveLoginUser", "password": "SuperSecretPassword99!"},
                headers={"Origin": "http://localhost:3000", "X-Request-Id": "req-log-check-1"},
            )
            assert r.status_code == 401

        # Trigger Pydantic 422 validation error with sensitive password value
        r422 = client.post(
            "/api/auth/login",
            json={"password": "RawBadPassword123"},
            headers={"Origin": "http://localhost:3000", "X-Request-Id": "req-log-check-422"},
        )
        assert r422.status_code == 422
    finally:
        root_logger.removeHandler(cap_handler)

    login_logs = [entry for entry in captured_records if entry.get("request_id") == "req-log-check-1"]
    assert len(login_logs) >= 2
    assert all("level" in entry and "timestamp" in entry for entry in login_logs)
    joined_login = json.dumps(login_logs)
    assert "SensitiveLoginUser" not in joined_login
    assert "SuperSecretPassword99!" not in joined_login

    val_logs = [entry for entry in captured_records if entry.get("request_id") == "req-log-check-422"]
    assert len(val_logs) >= 1
    assert "RawBadPassword123" not in json.dumps(val_logs)


def test_worker_jobs_include_job_id_in_json_logs_and_redact_username():
    captured_records = []
    formatter = app_logging.JsonLogFormatter()

    class _CaptureHandler(logging.Handler):
        def emit(self, record):
            captured_records.append(json.loads(formatter.format(record)))

    cap_handler = _CaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(cap_handler)

    fake_redis = MagicMock()
    fake_redis.get = AsyncMock(return_value=None)
    fake_redis.delete = AsyncMock()
    fake_session = MagicMock()

    async def _run():
        with patch("database.get_user_anime", return_value=[]), \
             patch("database.get_db") as mock_get_db, \
             patch("utils.cache_manager.cache.set", AsyncMock()):
            mock_get_db.return_value.__enter__.return_value = fake_session
            res = await worker_mod.compute_user_genre_weights(
                {"job_id": "job-weights-555", "redis": fake_redis},
                "PrivateWorkerUser",
            )
            assert res["status"] == "success"

    try:
        asyncio.run(_run())
    finally:
        root_logger.removeHandler(cap_handler)

    job_logs = [entry for entry in captured_records if entry.get("job_id") == "job-weights-555"]
    assert len(job_logs) >= 2
    assert all(entry["level"] == "INFO" for entry in job_logs)
    assert "PrivateWorkerUser" not in json.dumps(job_logs)


def test_fallback_logger_handles_unwritable_log_path_without_crashing(monkeypatch):
    import importlib
    import logging
    import utils.fallback_logger as fallback_logger

    fallback_logger._fallback_log.handlers.clear()
    monkeypatch.setattr(logging, "FileHandler", lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError("denied")))

    reloaded = importlib.reload(fallback_logger)
    try:
        assert reloaded._fallback_log.handlers
        assert isinstance(reloaded._fallback_log.handlers[0], logging.StreamHandler)
        assert "fallback_events.log" in reloaded._FALLBACK_LOG_PATH
    finally:
        reloaded._fallback_log.handlers.clear()
        monkeypatch.undo()
        importlib.reload(reloaded)
