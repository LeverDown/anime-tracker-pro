import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import database as db
    import main
    from core.security import create_access_token


def test_resolve_anime_uuid_never_crosses_id_spaces():
    row_anilist = uuid.uuid4()
    row_mal = uuid.uuid4()

    def make_session(existing_anilist=None, existing_mal=None):
        session = MagicMock()
        def fake_query(model):
            q = MagicMock()
            def fake_filter(expr):
                res = MagicMock()
                col_name = getattr(expr.left, "name", "")
                val = getattr(expr.right, "value", None)
                if col_name == "anilist_id" and val == existing_anilist:
                    res.first.return_value = (row_anilist,)
                elif col_name == "mal_id" and val == existing_mal:
                    res.first.return_value = (row_mal,)
                else:
                    res.first.return_value = None
                return res
            q.filter.side_effect = fake_filter
            return q
        session.query.side_effect = fake_query
        return session

    s = make_session(existing_anilist=100, existing_mal=100)
    assert db.resolve_anime_uuid(s, anilist_id=100) == row_anilist
    assert db.resolve_anime_uuid(s, mal_id=100) == row_mal
    # Un-namespaced bare int must not guess or cross ID spaces
    assert db.resolve_anime_uuid(s, 100) is None
    assert db.resolve_anime_uuid(s, "anilist_100") == row_anilist
    assert db.resolve_anime_uuid(s, "mal_100") == row_mal
    # If anilist_id=999 is not found and mal_id is None, must not match NULL mal_id rows
    assert db.resolve_anime_uuid(s, anilist_id=999, mal_id=None) is None


def test_save_collection_requires_explicit_id_and_ignores_client_catalog_metadata():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    user_session = MagicMock()
    user_session.query.return_value.filter.return_value.first.return_value = ("Alice",)

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main._resolve_server_catalog_metadata", new=AsyncMock(return_value={
            "idAniList": 113415,
            "idMal": 40748,
            "title_english": "JUJUTSU KAISEN",
            "title_romaji": "Jujutsu Kaisen",
            "episodes": 24,
            "year": 2020,
            "type": "TV",
            "images": {"jpg": {"large_image_url": "https://s4.anilist.co/official.jpg"}},
            "genres": [{"name": "Action"}],
        })),
        patch("main.db.save_anime_to_db") as mock_save,
        patch("core.series_grouper.enrich_anime_series", new=AsyncMock(return_value="Jujutsu Kaisen")),
        patch.object(main.app.state, "arq_pool", create=True) as mock_pool,
    ):
        mock_pool.enqueue_job = AsyncMock()
        mock_get_db.return_value.__enter__.return_value = user_session
        client.cookies.set("access_token", token)

        # Missing both anilist_id and mal_id -> 400
        bad = client.post("/api/collection", json={"username": "Alice", "anime_id": 40748, "status": "Watching"})
        assert bad.status_code == 400

        # Client sends spoofed title/image/episodes -> save_anime_to_db receives server catalog_data only
        ok = client.post(
            "/api/collection",
            json={
                "username": "Alice",
                "anilist_id": 113415,
                "mal_id": 40748,
                "title": "HACKED TITLE",
                "image_url": "https://evil.example/x.jpg",
                "episodes": 9999,
                "genres": "Fake",
                "status": "Watching",
                "score": 9,
            },
        )
        assert ok.status_code == 200
        mock_save.assert_called_once()
        kwargs = mock_save.call_args.kwargs
        assert kwargs["anilist_id"] == 113415
        assert kwargs["mal_id"] == 40748
        assert kwargs["catalog_data"]["title_romaji"] == "Jujutsu Kaisen"
        assert kwargs["catalog_data"]["episodes"] == 24


def test_save_collection_passes_none_for_omitted_score_and_status():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "Alice"})

    user_session = MagicMock()
    user_session.query.return_value.filter.return_value.first.return_value = ("Alice",)

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch("main._resolve_server_catalog_metadata", new=AsyncMock(return_value=None)),
        patch("main.db.save_anime_to_db") as mock_save,
        patch("core.series_grouper.enrich_anime_series", new=AsyncMock(return_value=None)),
        patch.object(main.app.state, "arq_pool", create=True) as mock_pool,
    ):
        mock_pool.enqueue_job = AsyncMock()
        mock_get_db.return_value.__enter__.return_value = user_session
        client.cookies.set("access_token", token)

        res = client.post(
            "/api/collection",
            json={"username": "Alice", "anilist_id": 113415, "mal_id": 40748, "status": "Watching"},
        )
        assert res.status_code == 200
        assert mock_save.call_args.kwargs["status"] == "Watching"
        assert mock_save.call_args.kwargs["score"] is None

        res2 = client.post(
            "/api/collection",
            json={"username": "Alice", "anilist_id": 113415, "mal_id": 40748, "score": 8.5},
        )
        assert res2.status_code == 200
        assert mock_save.call_args.kwargs["status"] is None
        assert mock_save.call_args.kwargs["score"] == 8.5
