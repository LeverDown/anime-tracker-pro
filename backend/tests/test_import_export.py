import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import create_access_token


def test_dedupe_import_items_merges_cross_referenced_duplicates_and_counts_invalid():
    items = [
        {"mal_id": 40748, "status": "Watching", "progress": 10},
        {"anilist_id": 113415, "mal_id": 40748, "status": "Completed", "progress": 24, "score": 9.0},
        {"title": "Missing IDs"},  # invalid
        {"anilist_id": 145064, "status": "Plan to Watch"},
    ]
    deduped, invalid = db._dedupe_import_items(items)
    assert invalid == 1
    assert len(deduped) == 2
    assert deduped[0]["anilist_id"] == 113415
    assert deduped[0]["mal_id"] == 40748
    assert deduped[0]["status"] == "Completed"
    assert deduped[0]["progress"] == 24
    assert deduped[1]["anilist_id"] == 145064


def test_export_collection_includes_seasons_json_and_both_ids():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    user_session = MagicMock()
    user_session.query.return_value.filter.return_value.first.return_value = ("Alice",)

    sample = db.AnimeListEntry(
        username="Alice",
        anime_id=113415,
        title="JUJUTSU KAISEN",
        image_url="https://s4.anilist.co/jjk.jpg",
        status="Completed",
        score=9.5,
        episodes=24,
        genres="Action",
        review="Great show",
        progress=24,
        seasons_json='[{"id": 113415, "name": "S1", "total": 24, "watched": 24}]',
        coop_friend_username="Bob",
        drop_reason=None,
        idMal=40748,
        custom_tags="favorite,shonen",
        private_notes="Rewatch before S3",
        score_story=9.0,
        score_art=10.0,
        score_sound=9.5,
        series_name="Jujutsu Kaisen",
        season_year=2020,
        anilist_id=113415,
    )

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main.db.get_user_anime", return_value=[sample]),
    ):
        mock_get_db.return_value.__enter__.return_value = user_session
        client.cookies.set("access_token", token)
        res = client.get("/api/collection/export", params={"username": "Alice"})

    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    row = data[0]
    assert row["anilist_id"] == 113415
    assert row["mal_id"] == 40748
    assert row["seasons_json"] == sample.seasons_json
    assert row["coop_friend_username"] == "Bob"
    assert row["custom_tags"] == "favorite,shonen"
    assert row["private_notes"] == "Rewatch before S3"
    assert row["score_story"] == 9.0


def test_import_accepts_collection_envelope_and_preserves_all_exported_fields():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    user_session = MagicMock()
    user_session.query.return_value.filter.return_value.first.return_value = ("Alice",)

    envelope = {
        "exported_by": "Alice",
        "version": "2.4.1",
        "collection": [
            {
                "anime_id": 113415,
                "anilist_id": 113415,
                "mal_id": 40748,
                "title": "JUJUTSU KAISEN",
                "status": "Completed",
                "score": 9.5,
                "episodes": 24,
                "progress": 24,
                "review": "Masterpiece",
                "seasons_json": '[{"id": 113415, "watched": 24}]',
                "coop_friend_username": "Bob",
                "custom_tags": "top10",
                "private_notes": "Keep Blu-ray",
                "score_story": 9.0,
                "score_art": 10.0,
                "score_sound": 9.5,
                "series_name": "Jujutsu Kaisen",
            }
        ],
    }

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main.db.batch_import_anime", return_value={"inserted": 1, "updated": 0, "failed": 0}) as mock_batch,
        patch.object(main.app.state, "arq_pool", create=True) as mock_pool,
    ):
        mock_pool.enqueue_job = AsyncMock()
        mock_get_db.return_value.__enter__.return_value = user_session
        client.cookies.set("access_token", token)

        res = client.post(
            "/api/import/animeschedule",
            params={"username": "Alice"},
            files={"file": ("export.json", json.dumps(envelope).encode("utf-8"), "application/json")},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 1
    assert body["updated"] == 0
    assert body["failed"] == 0
    imported = mock_batch.call_args[0][1]
    assert len(imported) == 1
    assert imported[0]["anilist_id"] == 113415
    assert imported[0]["mal_id"] == 40748
    assert imported[0]["review"] == "Masterpiece"
    assert imported[0]["seasons_json"] == '[{"id": 113415, "watched": 24}]'
    assert imported[0]["custom_tags"] == "top10"
    assert imported[0]["private_notes"] == "Keep Blu-ray"
    assert imported[0]["score_story"] == 9.0


def test_import_rejects_oversized_empty_row_limit_and_xxe_bombs():
    client = TestClient(main.app)
    main.limiter.enabled = False
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    try:
        # 1. Empty upload -> 400
        r_empty = client.post(
            "/api/import/mal",
            params={"username": "Alice"},
            files={"file": ("empty.xml", b"", "application/xml")},
        )
        assert r_empty.status_code == 400

        # 2. Oversized upload -> 413
        with patch.object(main, "MAX_IMPORT_FILE_SIZE", 64):
            r_big = client.post(
                "/api/import/animeschedule",
                params={"username": "Alice"},
                files={"file": ("big.json", b"[]" * 40, "application/json")},
            )
            assert r_big.status_code == 413

        # 3. XML Billion Laughs / DTD XXE -> 400 from defusedxml
        xxe_xml = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
            b'<myanimelist><anime><series_animedb_id>1</series_animedb_id>'
            b'<series_title>&lol2;</series_title></anime></myanimelist>'
        )
        r_xxe = client.post(
            "/api/import/mal",
            params={"username": "Alice"},
            files={"file": ("evil.xml", xxe_xml, "application/xml")},
        )
        assert r_xxe.status_code == 400

        # 4. Row cap exceeded -> 400
        with patch.object(main, "MAX_IMPORT_ROWS", 2):
            too_many = json.dumps([{"mal_id": 1}, {"mal_id": 2}, {"mal_id": 3}]).encode()
            r_rows = client.post(
                "/api/import/animeschedule",
                params={"username": "Alice"},
                files={"file": ("rows.json", too_many, "application/json")},
            )
            assert r_rows.status_code == 400
    finally:
        main.app.dependency_overrides.clear()


def test_import_validates_nested_types_resolves_titles_and_hides_internal_errors():
    client = TestClient(main.app)
    main.limiter.enabled = False
    main.app.dependency_overrides[main.get_current_user] = lambda: "Alice"

    try:
        # 1. Invalid top-level animelist envelope -> 400
        r_bad_env = client.post(
            "/api/import/animeschedule",
            params={"username": "Alice"},
            files={"file": ("bad.json", json.dumps({"animelist": {"shows": ["not-a-dict"]}}).encode(), "application/json")},
        )
        assert r_bad_env.status_code == 400

        # 2. Nested type validation: boolean ID / string media.title / invalid score safely skipped
        mixed_payload = [
            {"mal_id": True, "status": "Watching"},
            {"mal_id": 100, "media": {"title": "not-a-dict"}},
            {"mal_id": 200, "score": 999},
            {"anilist_id": 300, "status": "Watching", "score": 8.5},
        ]
        with (
            patch("main.db.batch_import_anime", return_value={"inserted": 1, "updated": 0, "failed": 0}) as mock_batch,
            patch.object(main.app.state, "arq_pool", create=True) as mock_pool,
        ):
            mock_pool.enqueue_job = AsyncMock()
            r_mixed = client.post(
                "/api/import/animeschedule",
                params={"username": "Alice"},
                files={"file": ("mixed.json", json.dumps(mixed_payload).encode(), "application/json")},
            )
        assert r_mixed.status_code == 200
        body = r_mixed.json()
        assert body["inserted"] == 1
        assert body["failed"] == 3
        assert len(mock_batch.call_args[0][1]) == 1

        # 3. Title-only animelist.shows: resolves real IDs cleanly and reports unmatched (never fake MD5 IDs)
        shows_payload = {
            "animelist": {
                "shows": {
                    "frieren-beyond-journeys-end": {"status": "Completed", "score": 9.0},
                    "totally-nonexistent-anime-slug-xyz": {"status": "Watching"},
                }
            }
        }
        with (
            patch("main._lookup_local_ids_by_title", return_value={"frieren beyond journeys end": (154587, 52991)}),
            patch("main.al.fetch_anilist", new=AsyncMock(return_value=([], {}))),
            patch("main.db.batch_import_anime", return_value={"inserted": 1, "updated": 0, "failed": 0}) as mock_batch2,
            patch.object(main.app.state, "arq_pool", create=True) as mock_pool2,
        ):
            mock_pool2.enqueue_job = AsyncMock()
            r_shows = client.post(
                "/api/import/animeschedule",
                params={"username": "Alice"},
                files={"file": ("gdpr.json", json.dumps(shows_payload).encode(), "application/json")},
            )
        assert r_shows.status_code == 200
        shows_body = r_shows.json()
        assert shows_body["inserted"] == 1
        assert shows_body["failed"] == 1
        assert shows_body["unmatched"] == ["Totally Nonexistent Anime Slug Xyz"]
        imported_shows = mock_batch2.call_args[0][1]
        assert imported_shows[0]["anilist_id"] == 154587
        assert imported_shows[0]["mal_id"] == 52991

        # 4. Internal exception returns generic 500 (never leaks exception message)
        with patch("main.db.batch_import_anime", side_effect=RuntimeError("SECRET_DB_DSN_LEAK")):
            r_err = client.post(
                "/api/import/animeschedule",
                params={"username": "Alice"},
                files={"file": ("ok.json", json.dumps([{"anilist_id": 10}]).encode(), "application/json")},
            )
        assert r_err.status_code == 500
        assert "SECRET_DB_DSN_LEAK" not in r_err.text
        assert r_err.json()["detail"] == "Import failed due to an internal server error."
    finally:
        main.app.dependency_overrides.clear()
