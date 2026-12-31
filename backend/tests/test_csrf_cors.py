from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import create_access_token
    from utils.cors import extract_origin_from_referer, get_allowed_origins, resolve_cors_origin


def test_cors_allowlist_rejects_wildcards_and_omits_unknown_origins(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, https://app.example.com/")
    assert resolve_cors_origin("http://localhost:3000") == "http://localhost:3000"
    assert resolve_cors_origin("https://app.example.com") == "https://app.example.com"
    assert resolve_cors_origin("https://evil.example.com") is None
    assert resolve_cors_origin("null") is None
    assert resolve_cors_origin(None) is None

    for bad in ("*", "http://localhost:3000,*", "https://*.example.com"):
        monkeypatch.setenv("CORS_ORIGINS", bad)
        with pytest.raises(ValueError, match="Wildcard CORS origin"):
            get_allowed_origins()


def test_cors_headers_omitted_for_unknown_origins(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    client = TestClient(main.app)

    res_unknown = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert res_unknown.status_code == 200
    assert "access-control-allow-origin" not in res_unknown.headers
    assert "access-control-allow-credentials" not in res_unknown.headers

    res_known = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert res_known.status_code == 200
    assert res_known.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert res_known.headers.get("access-control-allow-credentials") == "true"


def test_csrf_guard_blocks_cross_site_unsafe_methods_and_allows_allowlisted(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    client = TestClient(main.app)

    # Disallowed Origin across all unsafe methods
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        res = client.request(
            method,
            "/api/collection",
            headers={"Origin": "https://evil.example.com"},
        )
        assert res.status_code == 403
        assert "access-control-allow-origin" not in res.headers

    # Sandboxed iframe Origin: null
    res_null = client.post("/api/auth/logout", headers={"Origin": "null"})
    assert res_null.status_code == 403

    # Disallowed Referer when Origin is absent
    assert extract_origin_from_referer("https://evil.example.com/form") == "https://evil.example.com"
    res_ref = client.post(
        "/api/auth/logout",
        headers={"Referer": "https://evil.example.com/attack.html"},
    )
    assert res_ref.status_code == 403

    # Sec-Fetch-Site: cross-site without Origin/Referer
    res_fetch = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert res_fetch.status_code == 403

    # COOKIE_SAMESITE=none requires Origin/Referer on cookie-authenticated unsafe calls
    tok = create_access_token({"sub": "Alice"})
    with patch.object(main, "COOKIE_SAMESITE", "none"):
        client.cookies.set("access_token", tok)
        res_none_missing = client.post("/api/auth/logout")
        assert res_none_missing.status_code == 403

    # Allowlisted Origin passes CSRF check
    client.cookies.clear()
    res_allowed = client.post("/api/auth/logout", headers={"Origin": "http://localhost:3000"})
    assert res_allowed.status_code == 200
    assert res_allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
