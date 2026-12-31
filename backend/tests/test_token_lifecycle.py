import asyncio
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import (
        ACCESS_TOKEN_EXPIRE_SECONDS,
        ALGORITHM,
        REFRESH_TOKEN_EXPIRE_SECONDS,
        create_access_token,
        create_refresh_token,
        get_signing_secret,
        token_revocation_key,
        validate_jwt_secret,
    )
    from utils.cache_manager import CacheManager


class InMemoryStrictCache:
    def __init__(self):
        self.store = {}

    def get_sync(self, key, raise_on_error=False):
        return self.store.get(key)

    def set_sync(self, key, value, ttl=3600, raise_on_error=False):
        self.store[key] = value
        return True

    def set_if_absent_sync(self, key, value, ttl=3600, raise_on_error=True):
        if key in self.store:
            return False
        self.store[key] = value
        return True

    def delete_sync(self, key):
        self.store.pop(key, None)


def _extract_cookie_max_ages(set_cookie_headers: list[str]) -> dict[str, int]:
    ages = {}
    for header in set_cookie_headers:
        name = header.split("=", 1)[0].strip()
        m = re.search(r"Max-Age=(\d+)", header, re.IGNORECASE)
        if m:
            ages[name] = int(m.group(1))
    return ages


def test_validate_jwt_secret_rejects_missing_short_repeating_and_placeholders():
    for bad in (
        None,
        "",
        "   ",
        "too-short-secret",
        "a" * 40,
        "generate_a_random_secure_string_here",
        "changeme-1234567890-abcdefghijklmnop",
        "my_placeholder_key_1234567890_abcdef",
    ):
        with pytest.raises(ValueError):
            validate_jwt_secret(bad)

    valid = "9fK#2vL!8qP@4mZ$7xR%1wN^6bT&3cY*5hJ"
    assert validate_jwt_secret(valid) == valid


def test_lifespan_fails_startup_with_weak_jwt_secret(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/roninhub")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET", "generate_a_random_secure_string_here")

    async def _run():
        async with main.lifespan(main.app):
            pass

    with pytest.raises(RuntimeError, match="Invalid JWT_SECRET"):
        asyncio.run(_run())


def test_refresh_rotates_jti_blocks_replay_and_matches_cookie_max_age():
    client = TestClient(main.app)
    strict_cache = InMemoryStrictCache()
    secret = get_signing_secret()

    initial_refresh = create_refresh_token(data={"sub": "Alice"})
    initial_payload = jwt.decode(initial_refresh, secret, algorithms=[ALGORITHM])
    assert "jti" in initial_payload

    fake_session = MagicMock()
    fake_query = MagicMock()
    fake_session.query.return_value = fake_query
    fake_query.filter.return_value = fake_query
    fake_query.first.return_value = SimpleNamespace(username="Alice")

    with (
        patch("main.cache", strict_cache),
        patch("utils.cache_manager.cache", strict_cache),
        patch("main.db.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = fake_session
        client.cookies.set("refresh_token", initial_refresh)
        res = client.post("/api/auth/refresh")

        assert res.status_code == 200
        new_access = res.cookies["access_token"]
        new_refresh = res.cookies["refresh_token"]
        assert new_refresh != initial_refresh

        new_access_payload = jwt.decode(new_access, secret, algorithms=[ALGORITHM])
        new_refresh_payload = jwt.decode(new_refresh, secret, algorithms=[ALGORITHM])
        assert new_access_payload["jti"] != initial_payload["jti"]
        assert new_refresh_payload["jti"] != initial_payload["jti"]

        # Revocation must key by jti/hash, never the raw JWT string
        expected_key = token_revocation_key(initial_refresh, initial_payload)
        assert expected_key == f"blocked_token:jti:{initial_payload['jti']}"
        assert expected_key in strict_cache.store
        assert all(initial_refresh not in k for k in strict_cache.store)

        # Cookie Max-Age must match token expiry (15m / 7d), not 3600s
        ages = _extract_cookie_max_ages(res.headers.get_list("set-cookie"))
        assert abs(ages["access_token"] - ACCESS_TOKEN_EXPIRE_SECONDS) <= 2
        assert abs(ages["refresh_token"] - REFRESH_TOKEN_EXPIRE_SECONDS) <= 2

        # Replaying rotated refresh token must fail with 401
        client.cookies.clear()
        client.cookies.set("refresh_token", initial_refresh)
        replay_res = client.post("/api/auth/refresh")
        assert replay_res.status_code == 401


def test_redis_and_db_outages_return_503_not_401():
    client = TestClient(main.app)
    refresh_tok = create_refresh_token(data={"sub": "Alice"})
    access_tok = create_access_token(data={"sub": "Alice"})

    # Build a real CacheManager shell whose Redis client raises ConnectionError (no fail-open)
    broken_cache = CacheManager.__new__(CacheManager)
    broken_cache.default_ttl = 3600
    broken_cache.redis_sync_client = MagicMock()
    broken_cache.redis_sync_client.get.side_effect = RedisConnectionError("Redis offline")
    broken_cache.redis_sync_client.set.side_effect = RedisConnectionError("Redis offline")

    with (
        patch("main.cache", broken_cache),
        patch("utils.cache_manager.cache", broken_cache),
    ):
        client.cookies.clear()
        client.cookies.set("refresh_token", refresh_tok)
        res_refresh_503 = client.post("/api/auth/refresh")
        assert res_refresh_503.status_code == 503

        client.cookies.clear()
        client.cookies.set("access_token", access_tok)
        res_protected_503 = client.get("/api/collection", params={"username": "Alice"})
        assert res_protected_503.status_code == 503

    # DB OperationalError during refresh or get_current_user must also yield 503, not 401
    healthy_cache = InMemoryStrictCache()
    db_err = OperationalError("SELECT 1", {}, Exception("DB offline"))
    with (
        patch("main.cache", healthy_cache),
        patch("utils.cache_manager.cache", healthy_cache),
        patch("main.db.get_db", side_effect=db_err),
        patch("database.get_db", side_effect=db_err),
    ):
        client.cookies.clear()
        client.cookies.set("refresh_token", refresh_tok)
        res_db_refresh = client.post("/api/auth/refresh")
        assert res_db_refresh.status_code == 503

        client.cookies.clear()
        client.cookies.set("access_token", access_tok)
        res_db_protected = client.get("/api/collection", params={"username": "Alice"})
        assert res_db_protected.status_code == 503


def test_login_cookie_max_age_matches_token_expiry():
    client = TestClient(main.app)
    mem_cache = InMemoryStrictCache()

    with (
        patch("main.cache", mem_cache),
        patch("utils.cache_manager.cache", mem_cache),
        patch("main.db.login_user", return_value=(True, False, "Alice")),
    ):
        res = client.post("/api/auth/login", json={"username": "Alice", "password": "ValidPassword123!"})

    assert res.status_code == 200
    ages = _extract_cookie_max_ages(res.headers.get_list("set-cookie"))
    assert abs(ages["access_token"] - ACCESS_TOKEN_EXPIRE_SECONDS) <= 2
    assert abs(ages["refresh_token"] - REFRESH_TOKEN_EXPIRE_SECONDS) <= 2
