import hashlib
import importlib.util
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import ALGORITHM, SECRET_KEY, create_refresh_token


def _load_migration_module():
    path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "alembic",
        "versions",
        "f9b2c3d4e5f6_add_case_insensitive_user_unique_indexes.py",
    )
    spec = importlib.util.spec_from_file_location("mig_f9b2c3d4e5f6", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_validate_registration_input_rejects_invalid_username_email_password():
    # Bad username charset / length
    for bad_user in ["ab", "a" * 33, "bad user", "bad@name", "bad.name"]:
        with pytest.raises(HTTPException) as exc:
            main.validate_registration_input(bad_user, "ValidPass123", "user@example.com")
        assert exc.value.status_code == 400

    # Bad email format
    for bad_email in ["not-an-email", "user@localhost", "a b@example.com", f"{'a'*245}@example.com"]:
        with pytest.raises(HTTPException) as exc:
            main.validate_registration_input("Valid_User-1", "ValidPass123", bad_email)
        assert exc.value.status_code == 400

    # Password too short (< 8 chars)
    with pytest.raises(HTTPException) as exc:
        main.validate_registration_input("Valid_User-1", "short77", "user@example.com")
    assert exc.value.status_code == 400

    # Password > 72 UTF-8 bytes (25 3-byte chars = 75 bytes, even though len == 25)
    with pytest.raises(HTTPException) as exc:
        main.validate_registration_input("Valid_User-1", "あ" * 25, "user@example.com")
    assert exc.value.status_code == 400

    # Valid boundary: 72 UTF-8 bytes and 8 chars
    clean_u, clean_e = main.validate_registration_input("  Valid_User-1 ", "a" * 72, " User@Example.COM ")
    assert clean_u == "Valid_User-1"
    assert clean_e == "user@example.com"


def test_login_puts_stored_username_in_tokens_response_and_rehash():
    client = TestClient(main.app)
    main.limiter.enabled = False

    fake_session = MagicMock()
    fake_query = MagicMock()
    fake_session.query.return_value = fake_query
    fake_query.filter.return_value = fake_query

    with (
        patch("main.db.login_user", return_value=(True, True, "Alice")),
        patch("main.db.get_db") as mock_get_db,
        patch("main.cache.delete_sync") as mock_del,
    ):
        mock_get_db.return_value.__enter__.return_value = fake_session
        # Login using email with different case and short legacy password (proves login skips registration password validation)
        res = client.post("/api/auth/login", json={"username": "ALICE@example.com", "password": "legacy"})

    assert res.status_code == 200
    assert res.json()["username"] == "Alice"

    access_payload = jwt.decode(res.cookies["access_token"], SECRET_KEY, algorithms=[ALGORITHM])
    refresh_payload = jwt.decode(res.cookies["refresh_token"], SECRET_KEY, algorithms=[ALGORITHM])
    assert access_payload["sub"] == "Alice"
    assert refresh_payload["sub"] == "Alice"

    # Legacy rehash must filter by canonical stored username ("Alice"), not typed email
    filter_expr = fake_query.filter.call_args[0][0]
    assert filter_expr.right.value == "Alice"
    fake_query.update.assert_called_once()
    updated_hash = fake_query.update.call_args[0][0]["password"]
    assert updated_hash.startswith("$2")
    assert updated_hash != hashlib.sha256(b"legacy").hexdigest()
    deleted_keys = {c.args[0] for c in mock_del.call_args_list}
    assert "login_fails:alice" in deleted_keys
    assert "login_fails:alice@example.com" in deleted_keys
    assert "login_lock:alice" in deleted_keys
    assert "login_lock:alice@example.com" in deleted_keys


def test_refresh_uses_stored_canonical_username():
    client = TestClient(main.app)
    old_refresh = create_refresh_token(data={"sub": "alice"})

    fake_session = MagicMock()
    fake_query = MagicMock()
    fake_session.query.return_value = fake_query
    fake_query.filter.return_value = fake_query
    fake_query.first.return_value = SimpleNamespace(username="Alice")

    with (
        patch("main.cache.get_sync", return_value=None),
        patch("main.cache.set_if_absent_sync", return_value=True),
        patch("main.db.get_db") as mock_get_db,
    ):
        mock_get_db.return_value.__enter__.return_value = fake_session
        client.cookies.set("refresh_token", old_refresh)
        res = client.post("/api/auth/refresh")

    assert res.status_code == 200
    assert res.json()["username"] == "Alice"
    new_access = jwt.decode(res.cookies["access_token"], SECRET_KEY, algorithms=[ALGORITHM])
    new_refresh = jwt.decode(res.cookies["refresh_token"], SECRET_KEY, algorithms=[ALGORITHM])
    assert new_access["sub"] == "Alice"
    assert new_refresh["sub"] == "Alice"


def test_verify_owner_requires_exact_canonical_match():
    main.verify_owner("Alice", "Alice")

    for bad_target in ["alice", "Bob", ""]:
        with pytest.raises(HTTPException) as exc:
            main.verify_owner("Alice", bad_target)
        assert exc.value.status_code == 403


def test_add_user_rejects_case_insensitive_duplicate():
    fake_session = MagicMock()
    fake_query = MagicMock()
    fake_session.query.return_value = fake_query
    fake_query.filter.return_value = fake_query
    fake_query.first.return_value = SimpleNamespace(username="Alice", email="alice@example.com")

    with patch("database.get_db") as mock_get_db:
        mock_get_db.return_value.__enter__.return_value = fake_session
        ok = db.add_user("alice", "StrongPass123", "ALICE@example.com")

    assert ok is False
    fake_session.add.assert_not_called()


def test_migration_preflight_reports_duplicates_and_passes_when_clean():
    mig = _load_migration_module()

    clean_conn = MagicMock()
    clean_conn.execute.return_value.fetchall.side_effect = [[], []]
    mig.preflight_users_uniqueness(clean_conn)

    dirty_conn = MagicMock()
    dirty_conn.execute.return_value.fetchall.side_effect = [
        [("alice", ["Alice", "alice"])],
        [("dup@example.com", ["bob <DUP@example.com>", "carol <dup@example.com>"])],
    ]
    with pytest.raises(RuntimeError) as exc:
        mig.preflight_users_uniqueness(dirty_conn)
    msg = str(exc.value)
    assert "Alice" in msg and "alice" in msg
    assert "dup@example.com" in msg
