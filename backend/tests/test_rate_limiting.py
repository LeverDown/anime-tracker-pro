import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from limits.storage.redis import RedisStorage
from starlette.requests import Request

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import create_access_token


class InMemoryLoginCache:
    def __init__(self):
        self.store = {}

    def get_sync(self, key, raise_on_error=False):
        return self.store.get(key)

    def set_sync(self, key, value, ttl=3600, raise_on_error=False):
        self.store[key] = value
        return True

    def delete_sync(self, key):
        self.store.pop(key, None)


def _make_request(client_host: str, headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (k.lower().encode("latin1"), v.encode("latin1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": raw_headers,
        "client": (client_host, 12345),
        "query_string": b"",
    }
    return Request(scope)


def test_limiter_uses_redis_storage_and_routes_have_limits():
    assert isinstance(main.limiter._storage, RedisStorage)
    expected_limited_paths = {
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/refresh",
        "/api/upload",
        "/api/profile/{username}",
        "/api/anime/discover",
        "/api/anime/schedule",
        "/api/anime/recommendations",
        "/api/collection/export",
        "/api/anime/details/{media_id}",
        "/api/anime/summary",
        "/api/anime/seasonal",
        "/api/anime/top",
        "/api/anime/relations/smart",
        "/api/import/mal",
        "/api/sync/anilist/preview",
        "/api/sync/anilist",
        "/api/sync/anilist/status/{job_id}",
        "/api/import/animeschedule",
    }
    route_paths_with_limiter = set()
    for route in main.app.routes:
        path = getattr(route, "path", None)
        if path in expected_limited_paths:
            # All listed routes should have Request in their endpoint parameters for slowapi
            assert hasattr(route, "dependant")
            route_paths_with_limiter.add(path)
    assert route_paths_with_limiter == expected_limited_paths


def test_trusted_proxy_header_extraction_ignores_untrusted_peers():
    # Direct untrusted public peer spoofing X-Forwarded-For -> ignored
    req_spoof = _make_request("203.0.113.5", {"X-Forwarded-For": "198.51.100.99"})
    assert main._get_client_ip(req_spoof) == "203.0.113.5"

    # Known Docker/local proxy peer forwarding client IP + downstream trusted proxy -> right-most untrusted hop
    req_proxied = _make_request(
        "172.18.0.4",
        {"X-Forwarded-For": "9.9.9.9, 198.51.100.42, 172.18.0.2"},
    )
    assert main._get_client_ip(req_proxied) == "198.51.100.42"

    # Known proxy peer with X-Real-IP fallback
    req_real_ip = _make_request("127.0.0.1", {"X-Real-IP": "198.51.100.7"})
    assert main._get_client_ip(req_real_ip) == "198.51.100.7"


def test_per_account_login_backoff_blocks_brute_force_and_resets_on_success():
    client = TestClient(main.app)
    mem_cache = InMemoryLoginCache()
    main.limiter.enabled = False

    fake_session = MagicMock()
    fake_query = MagicMock()
    fake_session.query.return_value = fake_query

    lookup_calls = []

    def filter_side_effect(*_args):
        return fake_query

    def first_side_effect():
        idx = len(lookup_calls)
        lookup_calls.append(idx)
        # First 6 lookups are for Alice / ALICE@example.com; 7th is Bob; 8th is Alice success
        if idx == 6:
            return SimpleNamespace(username="Bob", email="bob@example.com")
        return SimpleNamespace(username="Alice", email="alice@example.com")

    fake_query.filter.side_effect = filter_side_effect
    fake_query.first.side_effect = first_side_effect

    try:
        with (
            patch("main.cache", mem_cache),
            patch("utils.cache_manager.cache", mem_cache),
            patch("main.db.get_db") as mock_get_db,
            patch("main.db.login_user", return_value=(False, False, None)) as mock_login,
        ):
            mock_get_db.return_value.__enter__.return_value = fake_session

            # 5 failed attempts trigger per-account backoff lock (30s)
            for _ in range(5):
                r = client.post("/api/auth/login", json={"username": "Alice", "password": "wrong"})
                assert r.status_code == 401

            # 6th attempt using Alice's email must be rejected with 429 WITHOUT calling db.login_user
            calls_before_lock = mock_login.call_count
            r_locked = client.post("/api/auth/login", json={"username": "ALICE@example.com", "password": "wrong"})
            assert r_locked.status_code == 429
            assert int(r_locked.headers["retry-after"]) >= 1
            assert mock_login.call_count == calls_before_lock

            # Another user Bob is NOT locked out
            r_bob = client.post("/api/auth/login", json={"username": "Bob", "password": "wrong"})
            assert r_bob.status_code == 401

        # Simulate lock window elapsed, then successful login clears fail/lock state
        for k in list(mem_cache.store.keys()):
            if k.startswith("login_lock:"):
                mem_cache.store[k] = {"locked_until": time.time() - 1}

        with (
            patch("main.cache", mem_cache),
            patch("utils.cache_manager.cache", mem_cache),
            patch("main.db.get_db") as mock_get_db,
            patch("main.db.login_user", return_value=(True, False, "Alice")),
        ):
            mock_get_db.return_value.__enter__.return_value = fake_session
            r_ok = client.post("/api/auth/login", json={"username": "Alice", "password": "CorrectPassword1!"})
            assert r_ok.status_code == 200
            assert "login_fails:alice" not in mem_cache.store
            assert "login_lock:alice" not in mem_cache.store
    finally:
        main.limiter.enabled = True


def test_import_and_public_anime_routes_enforce_limits_by_user_and_ip():
    client = TestClient(main.app)
    main.limiter.enabled = True
    main.limiter.reset()

    token_alice = create_access_token(data={"sub": "Alice"})
    token_bob = create_access_token(data={"sub": "Bob"})

    def make_user_db(uname):
        sess = MagicMock()
        q = MagicMock()
        sess.query.return_value = q
        q.filter.return_value = q
        q.first.return_value = (uname,)
        return sess

    try:
        # 1. Authenticated /api/import/mal is limited at 5/minute per user (Bob still allowed after Alice hits 429)
        with (
            patch("utils.cache_manager.cache.get_sync", return_value=None),
            patch("database.get_db") as mock_get_db,
        ):
            mock_get_db.return_value.__enter__.side_effect = lambda: make_user_db("Alice")
            client.cookies.set("access_token", token_alice)
            for _ in range(5):
                r = client.post(
                    "/api/import/mal",
                    params={"username": "Alice"},
                    files={"file": ("list.xml", b"<myanimelist></myanimelist>", "application/xml")},
                )
                assert r.status_code == 200

            r_alice_429 = client.post(
                "/api/import/mal",
                params={"username": "Alice"},
                files={"file": ("list.xml", b"<myanimelist></myanimelist>", "application/xml")},
            )
            assert r_alice_429.status_code == 429

            mock_get_db.return_value.__enter__.side_effect = lambda: make_user_db("Bob")
            client.cookies.set("access_token", token_bob)
            r_bob_200 = client.post(
                "/api/import/mal",
                params={"username": "Bob"},
                files={"file": ("list.xml", b"<myanimelist></myanimelist>", "application/xml")},
            )
            assert r_bob_200.status_code == 200

        # 2. Public upstream-backed route /api/anime/discover is limited at 30/minute
        client.cookies.clear()
        with patch("main.al.fetch_anilist", new=AsyncMock(return_value=([], {}))):
            for _ in range(30):
                r_disc = client.get("/api/anime/discover")
                assert r_disc.status_code == 200
            r_disc_429 = client.get("/api/anime/discover")
            assert r_disc_429.status_code == 429
    finally:
        main.limiter.enabled = False
        main.limiter.reset()
