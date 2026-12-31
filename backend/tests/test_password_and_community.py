from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import create_access_token, hash_password, verify_password


def _mock_user_session(user_obj):
    session = MagicMock()

    def _query_side_effect(model):
        q = MagicMock()
        if model is db.User:
            q.filter.return_value.first.return_value = user_obj
        else:
            q.filter.return_value.first.return_value = (user_obj.username,) if user_obj else None
        return q

    session.query.side_effect = _query_side_effect
    cm = MagicMock()
    cm.__enter__.return_value = session
    cm.__exit__.return_value = False
    return cm, session


def test_change_password_requires_valid_current_and_updates_hash():
    client = TestClient(main.app)
    token = create_access_token(data={"sub": "Alice"})
    headers = {"Authorization": f"Bearer {token}", "Origin": "http://localhost:3000"}

    old_hash = hash_password("OldPassword123")
    user_obj = SimpleNamespace(username="Alice", password=old_hash)

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
    ):
        mock_get_db.side_effect = lambda: _mock_user_session(user_obj)[0]

        # Wrong current password -> 400
        res_bad = client.post(
            "/api/auth/change-password",
            json={"current_password": "WrongPassword", "new_password": "NewPassword123"},
            headers=headers,
        )
        assert res_bad.status_code == 400

        # Too short new password -> 400
        res_short = client.post(
            "/api/auth/change-password",
            json={"current_password": "OldPassword123", "new_password": "short"},
            headers=headers,
        )
        assert res_short.status_code == 400

        # Valid password change -> 200 and updates hash
        cm, session = _mock_user_session(user_obj)
        mock_get_db.side_effect = None
        mock_get_db.return_value = cm
        res_ok = client.post(
            "/api/auth/change-password",
            json={"current_password": "OldPassword123", "new_password": "NewPassword456"},
            headers=headers,
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["message"] == "Password updated successfully"
        assert user_obj.password != old_hash
        ok, _ = verify_password("NewPassword456", user_obj.password)
        assert ok is True
        session.commit.assert_called_once()


def test_community_feed_returns_public_watch_history():
    client = TestClient(main.app)
    ts = datetime(2026, 12, 31, 10, 30, 0, tzinfo=timezone.utc)
    fake_rows = [
        (
            SimpleNamespace(episode_num=5, timestamp=ts),
            SimpleNamespace(username="PublicUser"),
            SimpleNamespace(title_english="Frieren", title_romaji="Sousou no Frieren", anilist_id=154587, mal_id=52991),
        )
    ]

    session = MagicMock()
    (
        session.query.return_value.join.return_value.join.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value
    ) = fake_rows
    cm = MagicMock()
    cm.__enter__.return_value = session
    cm.__exit__.return_value = False

    with patch("database.get_db", return_value=cm):
        res = client.get("/api/community/feed?limit=10")

    assert res.status_code == 200
    data = res.json()["data"]
    assert len(data) == 1
    assert data[0] == {
        "username": "PublicUser",
        "action": "Watched Episode 5",
        "anime_title": "Frieren",
        "anime_id": 154587,
        "timestamp": ts.isoformat(),
    }
