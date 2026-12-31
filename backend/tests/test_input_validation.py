import importlib.util
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main


def _load_unescape_migration():
    path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "alembic",
        "versions",
        "d4f5a6b7c8d9_unescape_review_and_custom_text_fields.py",
    )
    spec = importlib.util.spec_from_file_location("unescape_mig", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unbounded_and_invalid_inputs_rejected_with_422():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    try:
        # Score bounds (0..10) & invalid status enum
        for payload in (
            {"username": "Alice", "anilist_id": 100, "score": -1},
            {"username": "Alice", "anilist_id": 100, "score": 10.5},
            {"username": "Alice", "anilist_id": 100, "status": "BOGUS_STATUS"},
            {"username": "Alice", "anilist_id": 100, "drop_reason": "x" * 501},
        ):
            r = client.post("/api/collection", json=payload)
            assert r.status_code == 422

        assert client.post("/api/collection/score", json={"username": "Alice", "anilist_id": 1, "score": 11}).status_code == 422
        assert client.post("/api/collection/score", json={"username": "Alice", "anilist_id": 1, "score": -0.5}).status_code == 422

        # StatusUpdate enum
        assert client.patch("/api/anime/anilist_1/status", json={"status": "INVALID"}).status_code == 422

        # Preferences bounds (watch_rate_per_day 1..50, valid theme)
        assert client.patch("/api/user/preferences", json={"watch_rate_per_day": 0}).status_code == 422
        assert client.patch("/api/user/preferences", json={"watch_rate_per_day": 51}).status_code == 422
        assert client.patch("/api/user/preferences", json={"theme": "UNKNOWN_THEME"}).status_code == 422

        # Review & custom fields bounds
        assert client.post("/api/collection/review", json={"username": "Alice", "anilist_id": 1, "review": "x" * 10001}).status_code == 422
        assert client.post("/api/collection/custom", json={"username": "Alice", "anilist_id": 1, "score_story": 12}).status_code == 422
        assert client.post("/api/collection/custom", json={"username": "Alice", "anilist_id": 1, "custom_tags": "x" * 501}).status_code == 422

        # Page sizes & query bounds (perPage 1..50)
        assert client.get("/api/anime/discover", params={"perPage": 51}).status_code == 422
        assert client.get("/api/anime/discover", params={"per_page": 0}).status_code == 422
        assert client.get("/api/anime/discover", params={"mode": "invalid"}).status_code == 422
        assert client.get("/api/anime/recommendations", params={"username": "Alice", "perPage": 51}).status_code == 422
        assert client.get("/api/anime/recommendations", params={"username": "Alice", "perPage": 0}).status_code == 422
        assert client.get("/api/anime/seasonal", params={"year": 2026, "season": "MONSOON"}).status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_progress_validates_against_known_episode_count_and_preserves_seasons_json():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    anime_id = uuid.uuid4()
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.first.return_value = SimpleNamespace(id=anime_id, episodes=12)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_session

    try:
        with (
            patch("database.get_db", return_value=mock_ctx),
            patch("database.resolve_anime_uuid", return_value=anime_id),
        ):
            # Progress > known episode count (12) -> 422, nothing written
            r_over = client.post(
                "/api/collection/progress",
                json={"username": "Alice", "anilist_id": 100, "episode_progress": 13},
            )
            assert r_over.status_code == 422
            mock_session.execute.assert_not_called()

            # Valid progress without seasons_json -> does NOT wipe seasons_json (only 2 executes: update progress + watch_history)
            r_ok = client.post(
                "/api/collection/progress",
                json={"username": "Alice", "anilist_id": 100, "episode_progress": 12},
            )
            assert r_ok.status_code == 200
            executed_sql = "\n".join(str(c.args[0]) for c in mock_session.execute.call_args_list)
            assert "SET seasons_json" not in executed_sql
    finally:
        main.app.dependency_overrides.clear()


def test_review_and_custom_fields_store_raw_text_and_apply_partial_updates():
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    raw_text = "It's <great> & \"memorable\"!"
    try:
        with patch("database.update_review", return_value=True) as mock_rev:
            r_rev = client.post(
                "/api/collection/review",
                json={"username": "Alice", "anilist_id": 100, "review": raw_text},
            )
            assert r_rev.status_code == 200
            # Must NOT html.escape (&amp; / &#x27;) before persisting
            assert mock_rev.call_args.args[2] == raw_text

        anime_id = uuid.uuid4()
        mock_session = MagicMock()
        mock_query = MagicMock()
        mock_session.query.return_value = mock_query
        mock_query.filter.return_value = mock_query
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_session

        with (
            patch("database.get_db", return_value=mock_ctx),
            patch("database.resolve_anime_uuid", return_value=anime_id),
        ):
            r_custom = client.post(
                "/api/collection/custom",
                json={"username": "Alice", "anilist_id": 100, "private_notes": raw_text, "score_story": 9.5},
            )
            assert r_custom.status_code == 200
            update_dict = mock_query.update.call_args.args[0]
            assert update_dict == {"private_notes": raw_text, "score_story": 9.5}
            # Omitted fields must NOT be present in UPDATE (never overwritten with NULL)
            assert "custom_tags" not in update_dict
            assert "score_art" not in update_dict
            assert "score_sound" not in update_dict
    finally:
        main.app.dependency_overrides.clear()


def test_unescape_migration_helper_restores_raw_text():
    mig = _load_unescape_migration()
    val, changed = mig._unescape_if_changed("Tom &amp; Jerry &lt;3 &#x27;ok&#x27; &quot;hi&quot;")
    assert changed is True
    assert val == "Tom & Jerry <3 'ok' \"hi\""

    plain, changed_plain = mig._unescape_if_changed("Normal review without entities")
    assert changed_plain is False
    assert plain == "Normal review without entities"
