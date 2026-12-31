import asyncio
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

with patch("redis.Redis.ping", return_value=True):
    import main
    from core import settings as settings_mod


BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


def test_validate_settings_rejects_missing_or_invalid_env_and_parses_valid(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.example:5432/roninhub")
    monkeypatch.setenv("REDIS_URL", "redis://redis.example:6379/0")
    monkeypatch.setenv("JWT_SECRET", "Valid-32Byte-Prod-Signing-Secret-123456")
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com")
    monkeypatch.setenv("DB_POOL_SIZE", "12")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "24")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "45")

    parsed = settings_mod.validate_settings()
    assert parsed.database_url == "postgresql://user:pass@db.example:5432/roninhub"
    assert parsed.redis_url == "redis://redis.example:6379/0"
    assert parsed.db_pool_size == 12
    assert parsed.db_max_overflow == 24
    assert parsed.db_pool_timeout == 45

    # Missing REDIS_URL must fail loudly (no silent localhost default)
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        settings_mod.validate_settings()

    # Invalid REDIS_URL scheme must fail
    monkeypatch.setenv("REDIS_URL", "http://bad-scheme:6379/0")
    with pytest.raises(RuntimeError, match="Invalid environment settings"):
        settings_mod.validate_settings()

    # Wildcard CORS origin with credentials must fail
    monkeypatch.setenv("REDIS_URL", "redis://redis.example:6379/0")
    monkeypatch.setenv("CORS_ORIGINS", "*")
    with pytest.raises(RuntimeError, match="CORS"):
        settings_mod.validate_settings()


def test_import_time_env_validation_runs_before_db_and_redis_connections():
    # Subprocess with missing REDIS_URL & weak JWT_SECRET importing main must fail at validation before touching Redis/DB
    env = dict(os.environ)
    env["DATABASE_URL"] = "postgresql://user:password@127.0.0.1:59999/roninhub"
    env["JWT_SECRET"] = "weak"
    env.pop("REDIS_URL", None)

    proc = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode != 0
    assert "CRITICAL_FAILURE" in proc.stderr or "CRITICAL_FAILURE" in proc.stdout


def test_main_lifespan_skips_alembic_and_removes_auto_stamp(monkeypatch):
    main_source = (BACKEND_DIR / "main.py").read_text(encoding="utf-8")
    assert "alembic.command.stamp" not in main_source
    assert "alembic.command.upgrade" not in main_source

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:password@localhost:5432/roninhub")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET", "Valid-32Byte-Prod-Signing-Secret-123456")

    fake_pool = MagicMock()
    fake_pool.aclose = AsyncMock()

    async def _run():
        with patch.object(main, "create_pool", AsyncMock(return_value=fake_pool)):
            async with main.lifespan(main.app):
                assert main.app.state.arq_pool is fake_pool
            fake_pool.aclose.assert_awaited_once()

    asyncio.run(_run())


def test_docker_compose_prod_requires_secrets_and_one_shot_migrate():
    compose_text = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")

    # Required secrets must fail compose interpolation when unset/empty
    assert "${POSTGRES_PASSWORD:?" in compose_text
    assert "${JWT_SECRET:?" in compose_text

    # Dedicated one-shot migrate service running alembic upgrade head
    assert "\n  migrate:\n" in compose_text
    assert 'restart: "no"' in compose_text
    assert '["alembic", "upgrade", "head"]' in compose_text

    # Both backend and worker depend on migrate completing cleanly
    backend_block = compose_text.split("\n  backend:\n", 1)[1].split("\n  worker:\n", 1)[0]
    worker_block = compose_text.split("\n  worker:\n", 1)[1].split("\n  frontend:\n", 1)[0]
    for block in (backend_block, worker_block):
        assert "migrate:" in block
        assert "condition: service_completed_successfully" in block
