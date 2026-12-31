from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import create_access_token, create_refresh_token, token_revocation_key


class InMemoryBlocklist:
    def __init__(self):
        self.store = {}

    def set_sync(self, key, value, ttl=3600, raise_on_error=False):
        self.store[key] = value
        return True

    def get_sync(self, key, raise_on_error=False):
        return self.store.get(key)

    def set_if_absent_sync(self, key, value, ttl=3600, raise_on_error=True):
        if key in self.store:
            return False
        self.store[key] = value
        return True

    def delete_sync(self, key):
        self.store.pop(key, None)


def _mock_db_with_users(existing_users: set[str]):
    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    query.filter.return_value = query

    def fake_first():
        # Inspect filter value if available; fall back to membership in existing_users
        return SimpleNamespace(username=next(iter(existing_users))) if existing_users else None

    query.first.side_effect = fake_first
    return session


def test_logout_succeeds_with_missing_or_expired_access_token_and_revokes_refresh():
    client = TestClient(main.app)
    blocklist = InMemoryBlocklist()

    refresh_tok = create_refresh_token(data={"sub": "Alice"})
    expired_access = create_access_token(data={"sub": "Alice"}, expires_delta=timedelta(seconds=-10))

    with (
        patch("main.cache", blocklist),
        patch("utils.cache_manager.cache", blocklist),
    ):
        # 1. Missing access token, valid refresh token
        client.cookies.set("refresh_token", refresh_tok)
        res1 = client.post("/api/auth/logout")
        assert res1.status_code == 200
        assert token_revocation_key(refresh_tok) in blocklist.store
        assert all(refresh_tok not in k for k in blocklist.store)
        set_cookies_1 = "\n".join(res1.headers.get_list("set-cookie"))
        assert "access_token=" in set_cookies_1
        assert "refresh_token=" in set_cookies_1

        # 2. Expired access token, valid refresh token
        refresh_tok_2 = create_refresh_token(data={"sub": "Alice"})
        client.cookies.set("access_token", expired_access)
        client.cookies.set("refresh_token", refresh_tok_2)
        res2 = client.post("/api/auth/logout")
        assert res2.status_code == 200
        assert token_revocation_key(refresh_tok_2) in blocklist.store
        assert token_revocation_key(expired_access) in blocklist.store
        assert all(expired_access not in k for k in blocklist.store)


def test_delete_account_revokes_tokens_clears_cookies_and_rejects_deleted_user_tokens():
    client = TestClient(main.app)
    blocklist = InMemoryBlocklist()
    existing_users = {"Alice"}

    access_tok = create_access_token(data={"sub": "Alice"})
    refresh_tok = create_refresh_token(data={"sub": "Alice"})

    def fake_delete_user(username):
        existing_users.discard(username)

    def make_session():
        session = MagicMock()
        query = MagicMock()
        session.query.return_value = query
        query.filter.return_value = query
        query.first.side_effect = lambda: ("Alice",) if "Alice" in existing_users else None
        return session

    with (
        patch("main.cache", blocklist),
        patch("utils.cache_manager.cache", blocklist),
        patch("main.db.delete_user_account", side_effect=fake_delete_user) as mock_delete,
        patch("database.get_db") as mock_get_db,
        patch("main.db.get_db") as mock_main_get_db,
    ):
        mock_get_db.return_value.__enter__.side_effect = make_session
        mock_main_get_db.return_value.__enter__.side_effect = make_session

        client.cookies.set("access_token", access_tok)
        client.cookies.set("refresh_token", refresh_tok)
        res = client.delete("/api/user/account", params={"username": "Alice"})

        assert res.status_code == 200
        assert res.json()["message"] == "IDENTITY_TERMINATED"
        mock_delete.assert_called_once_with("Alice")
        assert token_revocation_key(access_tok) in blocklist.store
        assert token_revocation_key(refresh_tok) in blocklist.store
        set_cookies = "\n".join(res.headers.get_list("set-cookie"))
        assert "access_token=" in set_cookies
        assert "refresh_token=" in set_cookies

        # Even if a second device still holds an unexpired token for the deleted user,
        # get_current_user must reject it because the user no longer exists (and token is revoked).
        other_device_access = create_access_token(data={"sub": "Alice"})
        client.cookies.clear()
        client.cookies.set("access_token", other_device_access)
        res_protected = client.get("/api/collection", params={"username": "Alice"})
        assert res_protected.status_code == 401

        other_device_refresh = create_refresh_token(data={"sub": "Alice"})
        client.cookies.clear()
        client.cookies.set("refresh_token", other_device_refresh)
        res_refresh = client.post("/api/auth/refresh")
        assert res_refresh.status_code == 401


def test_get_current_user_rejects_revoked_token_even_if_user_exists():
    client = TestClient(main.app)
    blocklist = InMemoryBlocklist()
    access_tok = create_access_token(data={"sub": "Alice"})

    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    query.filter.return_value = query
    query.first.return_value = ("Alice",)

    with (
        patch("main.cache", blocklist),
        patch("utils.cache_manager.cache", blocklist),
        patch("database.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = session
        client.cookies.set("access_token", access_tok)

        # Logout revokes the access token
        logout_res = client.post("/api/auth/logout")
        assert logout_res.status_code == 200

        # Replaying the revoked access token must fail with 401
        client.cookies.set("access_token", access_tok)
        res = client.get("/api/collection", params={"username": "Alice"})
        assert res.status_code == 401
