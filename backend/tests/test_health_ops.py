import asyncio
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import core.worker as worker_mod
    import database as db
    import main


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_liveness_and_readiness_endpoints_with_timeouts():
    client = TestClient(main.app)

    # 1. Liveness routes
    for path in ("/health", "/health/live"):
        r = client.get(path)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert "timestamp" in body

    # 2. Readiness: both DB & Redis healthy -> 200
    ok_session = MagicMock()

    @contextmanager
    def _ok_db():
        yield ok_session

    fake_async_redis = MagicMock()
    fake_async_redis.ping = AsyncMock(return_value=True)

    with patch.object(main.db, "get_db", _ok_db), \
         patch.object(main.al.cache, "redis_client", fake_async_redis):
        for path in ("/health/ready", "/ready"):
            r = client.get(path)
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "ready"
            assert body["checks"] == {"database": "ok", "redis": "ok"}

    # 3. Readiness: DB unavailable -> 503 with sanitized check state
    @contextmanager
    def _broken_db():
        raise RuntimeError("postgresql://secret:password@db:5432/roninhub unreachable")
        yield  # pragma: no cover

    with patch.object(main.db, "get_db", _broken_db), \
         patch.object(main.al.cache, "redis_client", fake_async_redis):
        r = client.get("/health/ready")
        assert r.status_code == 503
        body = r.json()
        assert body["status"] == "not_ready"
        assert body["checks"] == {"database": "unavailable", "redis": "ok"}
        assert "secret" not in r.text

    # 4. Readiness: Redis timeout -> 503 with timeout indicator
    async def _slow_ping():
        await asyncio.sleep(5)
        return True

    slow_redis = MagicMock()
    slow_redis.ping = _slow_ping

    with patch.object(main, "HEALTH_CHECK_TIMEOUT_SECONDS", 0.05), \
         patch.object(main.db, "get_db", _ok_db), \
         patch.object(main.al.cache, "redis_client", slow_redis):
        r = client.get("/health/ready")
        assert r.status_code == 503
        body = r.json()
        assert body["status"] == "not_ready"
        assert body["checks"] == {"database": "ok", "redis": "timeout"}


def test_worker_startup_checks_db_and_redis_and_sets_health_interval():
    assert worker_mod.WorkerSettings.health_check_interval == 30

    ok_session = MagicMock()

    @contextmanager
    def _ok_db():
        yield ok_session

    fake_redis = MagicMock()
    fake_redis.ping = AsyncMock(return_value=True)

    async def _run():
        with patch.object(db, "get_db", _ok_db):
            await worker_mod.startup({"redis": fake_redis})

    asyncio.run(_run())
    ok_session.execute.assert_called_once()
    fake_redis.ping.assert_awaited_once()


def test_docker_compose_prod_ops_healthchecks_aof_and_grace_periods():
    compose_text = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")

    # Redis AOF persistence + volume
    assert '"--appendonly", "yes"' in compose_text
    assert "redis_data_prod:/data" in compose_text
    assert "\n  redis_data_prod:\n" in compose_text

    sections = {}
    for svc in ("db", "redis", "migrate", "backend", "worker", "frontend", "proxy"):
        marker = f"\n  {svc}:\n"
        assert marker in compose_text
        after = compose_text.split(marker, 1)[1]
        for nxt in ("db", "redis", "migrate", "backend", "worker", "frontend", "proxy"):
            if nxt != svc and f"\n  {nxt}:\n" in after:
                after = after.split(f"\n  {nxt}:\n", 1)[0]
        if "\nvolumes:\n" in after:
            after = after.split("\nvolumes:\n", 1)[0]
        sections[svc] = after

    # All long-running services have healthchecks and stop_grace_period
    for svc in ("db", "redis", "backend", "worker", "frontend", "proxy"):
        assert "healthcheck:" in sections[svc], f"{svc} missing healthcheck"
        assert "stop_grace_period:" in sections[svc], f"{svc} missing stop_grace_period"

    # Frontend and proxy wait for healthy dependencies
    assert "condition: service_healthy" in sections["frontend"]
    assert "condition: service_healthy" in sections["proxy"]

    # Worker env aligned with backend
    for env_key in (
        "CORS_ORIGINS=",
        "COOKIE_SAMESITE=",
        "INTERNAL_API_KEY=",
        "DB_POOL_SIZE=",
        "SENTRY_TRACES_SAMPLE_RATE=",
    ):
        assert env_key in sections["backend"]
        assert env_key in sections["worker"], f"worker missing {env_key}"
