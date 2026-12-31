import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.worker import sync_anilist_collection
    from utils.schedule_utils import ScheduleFetchError


def test_global_exception_handler_returns_generic_message_with_request_id(caplog):
    client = TestClient(main.app, raise_server_exceptions=False)
    main.limiter.enabled = False

    with patch("main.al.fetch_anilist", new=AsyncMock(side_effect=RuntimeError("SENSITIVE_SQL_DETAILS_123"))):
        res = client.get("/api/anime/discover", headers={"X-Request-Id": "req-abc-12345"})

    assert res.status_code == 500
    body = res.json()
    assert body["detail"] == "An internal server error occurred."
    assert body["request_id"] == "req-abc-12345"
    assert res.headers.get("x-request-id") == "req-abc-12345"
    assert "SENSITIVE_SQL_DETAILS_123" not in res.text
    assert "SENSITIVE_SQL_DETAILS_123" in caplog.text


def test_schedule_seasonal_and_sync_never_expose_exception_strings():
    client = TestClient(main.app)
    main.limiter.enabled = False

    # 1. Schedule 503 & 500 omit raw exception strings
    with patch("main.al.fetch_airing_schedule", new=AsyncMock(side_effect=ScheduleFetchError("INTERNAL_UPSTREAM_HOST:9999"))):
        r_sched_503 = client.get("/api/anime/schedule", params={"day": "monday"})
    assert r_sched_503.status_code == 503
    assert "INTERNAL_UPSTREAM_HOST" not in r_sched_503.text
    assert "request_id" in r_sched_503.json()

    with patch("main.al.fetch_airing_schedule", new=AsyncMock(side_effect=RuntimeError("SECRET_STACK_TRACE"))):
        r_sched_500 = client.get("/api/anime/schedule", params={"day": "monday"})
    assert r_sched_500.status_code == 500
    assert "SECRET_STACK_TRACE" not in r_sched_500.text
    assert "request_id" in r_sched_500.json()

    # 2. Seasonal 503 & 500 omit raw exception strings
    with patch("main.al.fetch_seasonal_intel", new=AsyncMock(side_effect=ScheduleFetchError("SEASONAL_INTERNAL_ERR"))):
        r_seas_503 = client.get("/api/anime/seasonal", params={"year": 2026, "season": "SPRING"})
    assert r_seas_503.status_code == 503
    assert "SEASONAL_INTERNAL_ERR" not in r_seas_503.text

    with patch("main.al.fetch_seasonal_intel", new=AsyncMock(side_effect=RuntimeError("SEASONAL_SECRET_ERR"))):
        r_seas_500 = client.get("/api/anime/seasonal", params={"year": 2026, "season": "SPRING"})
    assert r_seas_500.status_code == 500
    assert "SEASONAL_SECRET_ERR" not in r_seas_500.text

    # 3. Sync enqueue failure & worker exception sanitize stored error
    saved_states = {}

    async def fake_set(key, val, ttl=3600):
        saved_states[key] = val

    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"
    try:
        mock_pool = MagicMock()
        mock_pool.enqueue_job = AsyncMock(side_effect=ConnectionError("redis://internal:secret_pass@redis:6379"))
        with (
            patch.object(main.app.state, "arq_pool", mock_pool, create=True),
            patch("main.db.set_anilist_username"),
            patch("main.cache.set", side_effect=fake_set),
        ):
            r_sync = client.post(
                "/api/sync/anilist",
                json={"anilist_username": "AniAlice", "confirm": True},
            )
        assert r_sync.status_code == 503
        assert "secret_pass" not in r_sync.text
        stored_err = next(iter(saved_states.values()))["error"]
        assert "secret_pass" not in stored_err
    finally:
        main.app.dependency_overrides.clear()

    worker_store = {}

    class MemCache:
        async def set(self, k, v, ttl=3600):
            worker_store[k] = v

    with (
        patch("utils.cache_manager.cache", MemCache()),
        patch("anilist.fetch_anilist_user_list", new=AsyncMock(side_effect=RuntimeError("INTERNAL_WORKER_DB_ERR"))),
    ):
        res_worker = asyncio.run(sync_anilist_collection({"redis": None}, "job_err", "Alice", "AniAlice"))
    assert res_worker["status"] == "failed"
    assert "INTERNAL_WORKER_DB_ERR" not in res_worker["error"]


def test_internal_api_health_uses_hmac_compare_digest(monkeypatch):
    client = TestClient(main.app)
    monkeypatch.setenv("INTERNAL_API_KEY", "super-secret-internal-key-98765")

    assert client.get("/internal/api-health").status_code == 403
    assert client.get("/internal/api-health", headers={"X-Internal-Api-Key": "wrong-key"}).status_code == 403

    with patch("main.hmac.compare_digest", wraps=main.hmac.compare_digest) as spy_cmp:
        res_ok = client.get(
            "/internal/api-health",
            headers={"X-Internal-Api-Key": "super-secret-internal-key-98765"},
        )
    assert res_ok.status_code == 200
    spy_cmp.assert_called_once()
