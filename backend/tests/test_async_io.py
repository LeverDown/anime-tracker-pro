import asyncio
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import anilist as al
    import core.metadata_engine as metadata_engine_mod
    import core.worker as worker_mod
    import database as db
    import main
    from core.security import create_access_token


def _make_fake_async_client(response_obj, recorded_timeouts=None, recorded_urls=None, post_error=None):
    class _FakeClient:
        def __init__(self, *args, **kwargs):
            self._timeout = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, *args, **kwargs):
            if recorded_timeouts is not None:
                recorded_timeouts.append(self._timeout)
            if recorded_urls is not None:
                recorded_urls.append(url)
            return response_obj

        async def post(self, url, *args, **kwargs):
            if post_error is not None:
                raise post_error
            return response_obj

    return _FakeClient


def test_anilist_jikan_fallbacks_use_async_httpx_with_timeouts():
    assert not hasattr(al, "requests"), "anilist.py should not import synchronous requests"

    recorded_timeouts = []
    fake_jikan_item = {
        "mal_id": 101,
        "title": "Async Show",
        "title_english": "Async Show EN",
        "title_japanese": "JP",
        "episodes": 12,
        "score": 8.5,
        "images": {"jpg": {"large_image_url": "https://cdn.example/cover.jpg", "image_url": "https://cdn.example/cover.jpg"}},
        "genres": [{"name": "Action"}],
        "broadcast": {"time": "23:00", "timezone": "Asia/Tokyo"},
        "aired": {"from": "2025-01-10T00:00:00+00:00"},
    }
    post_err = al.httpx.ConnectError("AniList unreachable")

    async def _run():
        # 1. fetch_from_jikan
        sched_resp = MagicMock(status_code=200)
        sched_resp.json.return_value = {"data": [fake_jikan_item], "pagination": {"has_next_page": False}}
        with patch.object(al.httpx, "AsyncClient", _make_fake_async_client(sched_resp, recorded_timeouts)):
            items = await al.fetch_from_jikan("monday")
            assert len(items) == 1
            assert items[0]["mal_id"] == 101

        # 2. fetch_anilist fallback to Jikan when AniList fails
        al_resp = MagicMock(status_code=200)
        al_resp.raise_for_status = MagicMock()
        al_resp.json.return_value = {"data": [fake_jikan_item], "pagination": {"has_next_page": False, "items": {"total": 1}}}
        with patch.object(al.cache, "get", AsyncMock(return_value=None)), \
             patch.object(al.cache, "set", AsyncMock()), \
             patch("utils.fallback_logger.log_fallback_event"), \
             patch.object(al.httpx, "AsyncClient", _make_fake_async_client(al_resp, recorded_timeouts, post_error=post_err)):
            media, page_info = await al.fetch_anilist(mode="trending", perPage=10, page=1)
            assert len(media) == 1
            assert page_info["total"] == 1

        # 3. fetch_seasonal_intel fallback to Jikan
        season_resp = MagicMock(status_code=200)
        season_resp.raise_for_status = MagicMock()
        season_resp.json.return_value = {"data": [fake_jikan_item], "pagination": {"has_next_page": False}}
        with patch.object(al.cache, "get", AsyncMock(return_value=None)), \
             patch.object(al.cache, "set", AsyncMock()), \
             patch("utils.fallback_logger.log_fallback_event"), \
             patch.object(al.httpx, "AsyncClient", _make_fake_async_client(season_resp, recorded_timeouts, post_error=post_err)):
            seasonal = await al.fetch_seasonal_intel(2025, "WINTER", page=1)
            assert isinstance(seasonal, dict)
            assert any(isinstance(v, list) and len(v) == 1 for v in seasonal.values())

        # 4. fetch_anilist_top fallback to Jikan
        top_resp = MagicMock(status_code=200)
        top_resp.raise_for_status = MagicMock()
        top_resp.json.return_value = {"data": [fake_jikan_item], "pagination": {"has_next_page": False}}
        with patch.object(al.cache, "get", AsyncMock(return_value=None)), \
             patch.object(al.cache, "set", AsyncMock()), \
             patch("utils.fallback_logger.log_fallback_event"), \
             patch.object(al.httpx, "AsyncClient", _make_fake_async_client(top_resp, recorded_timeouts, post_error=post_err)):
            top_result = await al.fetch_anilist_top(page=1, perPage=10)
            assert top_result

    asyncio.run(_run())
    assert len(recorded_timeouts) >= 4
    assert all(t is not None and t > 0 for t in recorded_timeouts)


def test_metadata_engine_releases_db_before_http_and_uses_httpx_timeout():
    timeline = []
    active_sessions = 0
    recorded_timeouts = []

    @contextmanager
    def fake_get_db():
        nonlocal active_sessions
        active_sessions += 1
        timeline.append(("db_enter", active_sessions))
        sess = MagicMock()
        sess.query.return_value.filter.return_value.first.return_value = (12345, 6789, "Sample Show")
        try:
            yield sess
        finally:
            timeline.append(("db_exit", active_sessions))
            active_sessions -= 1

    async def fake_fetch_anilist_media(media_id, is_mal=False):
        timeline.append(("anilist_http", active_sessions))
        assert active_sessions == 0, "DB session must be closed before AniList HTTP call"
        return None  # Trigger Jikan fallback

    jikan_resp = MagicMock(status_code=200)
    jikan_resp.raise_for_status = MagicMock()
    jikan_resp.json.return_value = {
        "data": {
            "mal_id": 12345,
            "title": "Sample Show",
            "external": [{"name": "Official", "url": "https://example.com"}],
        }
    }

    class _TrackingJikanClient:
        def __init__(self, *args, **kwargs):
            recorded_timeouts.append(kwargs.get("timeout"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, *args, **kwargs):
            timeline.append(("jikan_http", active_sessions))
            assert active_sessions == 0, "DB session must be closed before Jikan HTTP call"
            return jikan_resp

    async def _run():
        with patch.object(metadata_engine_mod, "get_db", fake_get_db), \
             patch.object(metadata_engine_mod.cache, "get", AsyncMock(return_value=None)), \
             patch.object(metadata_engine_mod.cache, "set", AsyncMock()), \
             patch.object(metadata_engine_mod, "log_fallback_event"), \
             patch.object(metadata_engine_mod, "fetch_anilist_media", side_effect=fake_fetch_anilist_media), \
             patch.object(metadata_engine_mod.httpx, "AsyncClient", _TrackingJikanClient):
            result = await metadata_engine_mod.MetadataEngine().resolve_anime_details(12345)
            assert result["source"] == "jikan"

    asyncio.run(_run())
    assert timeline == [
        ("db_enter", 1),
        ("db_exit", 1),
        ("anilist_http", 0),
        ("jikan_http", 0),
    ]
    assert recorded_timeouts == [8.0]

    # Route check: /api/anime/details/{media_id} must not open main.db.get_db
    with patch.object(main.db, "get_db", side_effect=AssertionError("outer route DB session should not open")), \
         patch.object(main.MetadataEngine, "resolve_anime_details", AsyncMock(return_value={"source": "anilist", "data": {"id": 1}})), \
         patch.object(main.limiter, "enabled", False):
        client = TestClient(main.app)
        resp = client.get("/api/anime/details/1")
        assert resp.status_code == 200
        assert resp.json()["source"] == "anilist"


def test_worker_fetch_missing_metadata_releases_db_during_http_and_uses_async_jikan():
    timeline = []
    active_sessions = 0
    row_uuid = uuid.uuid4()
    call_idx = 0

    @contextmanager
    def fake_get_db():
        nonlocal active_sessions, call_idx
        call_idx += 1
        current = call_idx
        active_sessions += 1
        timeline.append((f"db_enter_{current}", active_sessions))
        sess = MagicMock()
        if current == 1:
            # First DB pass: return one item missing metadata
            sess.execute.return_value.fetchall.return_value = [(None, 555, "Test Show", row_uuid)]
        elif current == 2:
            # Persist update DB pass succeeds
            sess.begin_nested.return_value.__enter__ = MagicMock(return_value=None)
            sess.begin_nested.return_value.__exit__ = MagicMock(return_value=False)
        else:
            # Re-check loop returns no more missing items
            sess.execute.return_value.fetchall.return_value = []
        try:
            yield sess
        finally:
            timeline.append((f"db_exit_{current}", active_sessions))
            active_sessions -= 1

    async def fake_fetch_anilist_media(media_id, is_mal=False):
        timeline.append(("anilist_http", active_sessions))
        assert active_sessions == 0, "Worker DB session must be released before AniList HTTP"
        return None  # Trigger Jikan fallback

    jikan_resp = MagicMock(status_code=200)
    jikan_resp.json.return_value = {
        "data": {
            "images": {"jpg": {"large_image_url": "https://cdn.example/555.jpg"}},
            "genres": [{"name": "Sci-Fi"}],
        }
    }
    recorded_timeouts = []

    class _TrackingWorkerHttpClient:
        def __init__(self, *args, **kwargs):
            recorded_timeouts.append(kwargs.get("timeout"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, *args, **kwargs):
            timeline.append(("jikan_http", active_sessions))
            assert active_sessions == 0, "Worker DB session must be released before Jikan HTTP"
            return jikan_resp

    fake_redis = MagicMock()
    fake_redis.get = AsyncMock(return_value=None)
    fake_redis.delete = AsyncMock()
    fake_limiter = MagicMock()
    fake_limiter.acquire = AsyncMock()

    async def _run():
        with patch.object(db, "get_db", fake_get_db), \
             patch.object(al, "fetch_anilist_media", side_effect=fake_fetch_anilist_media), \
             patch("utils.rate_limiter.anilist_limiter", fake_limiter), \
             patch("utils.fallback_logger.log_fallback_event"), \
             patch.object(worker_mod.httpx, "AsyncClient", _TrackingWorkerHttpClient):
            await worker_mod.fetch_missing_metadata({"job_id": "job-1", "redis": fake_redis}, "alice")

    asyncio.run(_run())
    assert recorded_timeouts == [10.0]
    assert timeline == [
        ("db_enter_1", 1),
        ("db_exit_1", 1),
        ("anilist_http", 0),
        ("jikan_http", 0),
        ("db_enter_2", 1),
        ("db_exit_2", 1),
    ]


def test_episode_summary_uses_async_httpx():
    recorded_timeouts = []
    recorded_urls = []
    jikan_resp = MagicMock(status_code=200)
    jikan_resp.json.return_value = {"data": {"synopsis": "Hero wins the tournament."}}
    cache_set_mock = AsyncMock()

    with patch.object(main.cache, "get", AsyncMock(return_value=None)), \
         patch.object(main.cache, "set", cache_set_mock), \
         patch("httpx.AsyncClient", _make_fake_async_client(jikan_resp, recorded_timeouts, recorded_urls)), \
         patch.object(main.limiter, "enabled", False):
        client = TestClient(main.app)
        resp = client.get("/api/anime/summary?idMal=999&episode=4")

    assert resp.status_code == 200
    assert resp.json() == {"synopsis": "Hero wins the tournament."}
    assert recorded_timeouts == [10.0]
    assert recorded_urls == ["https://api.jikan.moe/v4/anime/999/episodes/4"]
    cache_set_mock.assert_awaited_once_with(
        "ep_summary:999:4",
        {"synopsis": "Hero wins the tournament."},
        ttl=3600,
    )


def test_sync_db_calls_offloaded_to_threadpool_in_async_routes():
    headers = {"Origin": "http://localhost:3000"}

    real_to_thread = asyncio.to_thread
    recorded_callables = []

    async def spy_to_thread(func, *args, **kwargs):
        recorded_callables.append(getattr(func, "__name__", None) or getattr(func, "_mock_name", None) or repr(func))
        return await real_to_thread(func, *args, **kwargs)

    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "alice"
    try:
        # 1. GET /api/anime/recommendations
        with patch.object(main.asyncio, "to_thread", side_effect=spy_to_thread), \
             patch.object(main, "_fetch_user_genre_weights_sync", return_value={"Action": 1.0}), \
             patch.object(main, "_fetch_user_anime_ids_sync", return_value=set()), \
             patch.object(main.cache, "get", AsyncMock(return_value=None)), \
             patch.object(main.cache, "set", AsyncMock()), \
             patch.object(main.al, "fetch_anilist", AsyncMock(return_value=([{"mal_id": 1, "idMal": 10}], {"total": 1}))), \
             patch.object(main.limiter, "enabled", False):
            r1 = client.get("/api/anime/recommendations?username=alice")
            assert r1.status_code == 200

        # 2. POST /api/collection
        with patch.object(main.asyncio, "to_thread", side_effect=spy_to_thread), \
             patch.object(main, "_has_complete_local_catalog_sync", return_value=True), \
             patch.object(main.db, "save_anime_to_db", return_value={"anilist_id": 100, "mal_id": 200}), \
             patch("core.series_grouper.enrich_anime_series", AsyncMock(return_value=None)), \
             patch.object(main, "enqueue_debounced_job", AsyncMock()), \
             patch.object(main.limiter, "enabled", False):
            r2 = client.post(
                "/api/collection",
                json={"username": "alice", "anilist_id": 100, "status": "Watching"},
                headers=headers,
            )
            assert r2.status_code == 200

        # 3. DELETE /api/collection
        with patch.object(main.asyncio, "to_thread", side_effect=spy_to_thread), \
             patch.object(main.db, "delete_anime_from_db", return_value=True), \
             patch.object(main, "enqueue_debounced_job", AsyncMock()), \
             patch.object(main.limiter, "enabled", False):
            r3 = client.delete("/api/collection?username=alice&anilist_id=100", headers=headers)
            assert r3.status_code == 200

        # 4. POST /api/sync/anilist
        fake_job = SimpleNamespace(job_id="sync-job-1")
        with patch.object(main.asyncio, "to_thread", side_effect=spy_to_thread), \
             patch.object(main.db, "set_anilist_username", return_value="alice_al"), \
             patch.object(main.cache, "set", AsyncMock()), \
             patch.object(main.app.state, "arq_pool", SimpleNamespace(enqueue_job=AsyncMock(return_value=fake_job)), create=True), \
             patch.object(main.limiter, "enabled", False):
            r4 = client.post(
                "/api/sync/anilist",
                json={"anilist_username": "alice_al", "confirm": True},
                headers=headers,
            )
            assert r4.status_code == 202
    finally:
        main.app.dependency_overrides.clear()

    assert "_fetch_user_genre_weights_sync" in recorded_callables
    assert "_fetch_user_anime_ids_sync" in recorded_callables
    assert "_has_complete_local_catalog_sync" in recorded_callables
    assert "save_anime_to_db" in recorded_callables
    assert "delete_anime_from_db" in recorded_callables
    assert "set_anilist_username" in recorded_callables
