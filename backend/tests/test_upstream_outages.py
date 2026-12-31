import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import anilist as al
    import core.metadata_engine as metadata_engine_mod
    import main


class _StatefulAsyncCache:
    def __init__(self):
        self.store = {}
        self.set_calls = []

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ttl=3600):
        self.set_calls.append((key, value, ttl))
        self.store[key] = value
        return True

    async def delete(self, key):
        self.store.pop(key, None)


def _fake_limiter():
    limiter = MagicMock()
    limiter.acquire = AsyncMock()
    limiter.update_limits = AsyncMock()
    return limiter


def test_discover_and_top_return_503_on_outage_serve_stale_and_never_cache_failures():
    mem_cache = _StatefulAsyncCache()
    client = TestClient(main.app)

    class _OutageHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, *args, **kwargs):
            raise al.httpx.ConnectError("AniList unreachable")

        async def get(self, *args, **kwargs):
            raise al.httpx.ConnectError("Jikan unreachable")

    class _HealthyHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            resp = MagicMock(status_code=200, headers={})
            resp.raise_for_status = MagicMock()
            query_str = (json or {}).get("query", "")
            media_item = {
                "id": 101,
                "idMal": 202,
                "title": {"english": "Cached Show", "romaji": "Cached Show"},
                "coverImage": {"extraLarge": "https://cdn.example/101.jpg"},
                "averageScore": 88,
                "popularity": 1000,
                "episodes": 12,
                "genres": ["Action"],
                "format": "TV",
                "season": "WINTER",
                "seasonYear": 2025,
                "status": "FINISHED",
                "description": "Desc",
                "tags": [],
                "studios": {"nodes": []},
                "trailer": None,
                "relations": {"edges": []},
            }
            resp.json.return_value = {
                "data": {
                    "Page": {
                        "pageInfo": {"total": 1, "lastPage": 1, "hasNextPage": False},
                        "media": [media_item],
                    }
                }
            }
            return resp

    with patch.object(al, "cache", mem_cache), \
         patch.object(al, "anilist_limiter", _fake_limiter()), \
         patch.object(main.limiter, "enabled", False):
        # 1. Total outage with cold cache -> 503 (never empty 200 and never cached)
        with patch.object(al.httpx, "AsyncClient", lambda *a, **kw: _OutageHttpClient()):
            r_disc = client.get("/api/anime/discover?mode=top&page=1")
            r_top = client.get("/api/anime/top?page=1")
            assert r_disc.status_code == 503
            assert r_top.status_code == 503
            assert mem_cache.set_calls == []

        # 2. Populate cache cleanly via healthy upstream
        with patch.object(al.httpx, "AsyncClient", lambda *a, **kw: _HealthyHttpClient()):
            ok_disc = client.get("/api/anime/discover?mode=top&page=1")
            ok_top = client.get("/api/anime/top?page=1")
            assert ok_disc.status_code == 200
            assert ok_top.status_code == 200

        # Expire only fresh keys while leaving stale:* intact
        for k in [k for k in list(mem_cache.store.keys()) if not k.startswith("stale:")]:
            mem_cache.store.pop(k, None)
        sets_before_outage = len(mem_cache.set_calls)

        # 3. Total outage with stale cache -> serves stale 200 without overwriting cache
        with patch.object(al.httpx, "AsyncClient", lambda *a, **kw: _OutageHttpClient()):
            stale_disc = client.get("/api/anime/discover?mode=top&page=1")
            stale_top = client.get("/api/anime/top?page=1")
            assert stale_disc.status_code == 200
            assert stale_disc.json()["data"][0]["title"] == "Cached Show"
            assert stale_top.status_code == 200
            assert stale_top.json()["data"][0]["title"] == "Cached Show"
            assert len(mem_cache.set_calls) == sets_before_outage


def test_metadata_engine_returns_503_on_outage_keeps_404_when_absent_and_serves_stale():
    mem_cache = _StatefulAsyncCache()
    client = TestClient(main.app)

    def _make_router_client(al_action, jk_action):
        class _RouterClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def post(self, *args, **kwargs):
                return al_action()

            async def get(self, *args, **kwargs):
                return jk_action()

        return _RouterClient

    with patch.object(metadata_engine_mod, "cache", mem_cache), \
         patch.object(al, "cache", mem_cache), \
         patch.object(al, "anilist_limiter", _fake_limiter()), \
         patch.object(metadata_engine_mod, "_lookup_local_anime_ids", return_value=None), \
         patch.object(main.limiter, "enabled", False):

        # 1. Both AniList & Jikan return 404 -> confirmed 404 (not cached)
        resp_404 = al.httpx.Response(404, request=al.httpx.Request("POST", "https://graphql.anilist.co"))
        jk_404 = al.httpx.Response(404, request=al.httpx.Request("GET", "https://api.jikan.moe/v4/anime/999999/full"))
        with patch("httpx.AsyncClient", _make_router_client(lambda: resp_404, lambda: jk_404)):
            r = client.get("/api/anime/details/999999")
            assert r.status_code == 404
            assert mem_cache.set_calls == []

        # 2. AniList outage + Jikan 404 -> must return 503 (cannot confirm absent when AniList errored!)
        def _raise_al():
            raise al.httpx.ConnectError("AniList down")

        with patch("httpx.AsyncClient", _make_router_client(_raise_al, lambda: jk_404)):
            r = client.get("/api/anime/details/12345")
            assert r.status_code == 503

        # 3. Populate fresh + stale provider cache, expire fresh key, verify stale served on total outage
        asyncio.run(
            metadata_engine_mod.MetadataEngine().set_cached_provider_data(
                "anilist", "12345", {"data": {"title": "Stale Anime"}, "source": "anilist"}, ttl_seconds=60
            )
        )
        mem_cache.store.pop("provider_cache:anilist:12345", None)

        def _raise_jk():
            raise al.httpx.ConnectError("Jikan down")

        with patch("httpx.AsyncClient", _make_router_client(_raise_al, _raise_jk)):
            r = client.get("/api/anime/details/12345")
            assert r.status_code == 200
            assert r.json()["data"]["title"] == "Stale Anime"


def test_relations_and_sync_preview_map_outages_to_503_and_preserve_404():
    mem_cache = _StatefulAsyncCache()
    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "alice"

    try:
        with patch.object(al, "cache", mem_cache), \
             patch.object(al, "anilist_limiter", _fake_limiter()), \
             patch.object(main.limiter, "enabled", False):
            # 1. Upstream 500 on relations -> 503 and nothing cached
            resp_500 = MagicMock(status_code=500, headers={}, text="Internal Server Error")
            resp_500.raise_for_status.side_effect = al.httpx.HTTPStatusError(
                "500", request=MagicMock(), response=resp_500
            )
            with patch.object(al.httpx, "AsyncClient") as mock_http:
                inst = MagicMock()
                inst.__aenter__ = AsyncMock(return_value=inst)
                inst.__aexit__ = AsyncMock(return_value=False)
                inst.post = AsyncMock(return_value=resp_500)
                mock_http.return_value = inst

                r_rel = client.get("/api/anime/relations/smart?idMal=123")
                assert r_rel.status_code == 503
                assert mem_cache.set_calls == []

                # 2. Upstream 500 on user preview -> 503 (not false 404)
                r_prev = client.get("/api/sync/anilist/preview?anilist_username=someone")
                assert r_prev.status_code == 503

            # 3. Confirmed 404 on user preview -> 404
            resp_404 = MagicMock(status_code=404, headers={}, text="Not Found")
            with patch.object(al.httpx, "AsyncClient") as mock_http:
                inst = MagicMock()
                inst.__aenter__ = AsyncMock(return_value=inst)
                inst.__aexit__ = AsyncMock(return_value=False)
                inst.post = AsyncMock(return_value=resp_404)
                mock_http.return_value = inst

                r_prev_missing = client.get("/api/sync/anilist/preview?anilist_username=missinguser")
                assert r_prev_missing.status_code == 404
    finally:
        main.app.dependency_overrides.clear()


def test_schedule_and_seasonal_serve_stale_cache_before_503():
    mem_cache = _StatefulAsyncCache()
    stale_sched = [{"title": "Stale Monday Show", "source": "anilist"}]
    stale_seasonal = {"data": [{"title": "Stale Seasonal Show"}], "page": 1, "has_next": False, "source": "anilist"}
    mem_cache.store["stale:schedule:monday:UTC"] = stale_sched
    mem_cache.store["stale:seasonal_intel:2026:SPRING:1"] = stale_seasonal

    async def _run():
        with patch.object(al, "cache", mem_cache), \
             patch.object(al, "fetch_from_anilist", AsyncMock(side_effect=al.AniListFetchError("down", 503))), \
             patch.object(al, "fetch_from_jikan", AsyncMock(side_effect=al.JikanFetchError("down", 503))), \
             patch("anilist.log_fallback_event"), \
             patch.object(al, "anilist_limiter", _fake_limiter()):
            sched_res = await al.fetch_airing_schedule("monday", "UTC")
            assert sched_res == stale_sched

            err_al_resp = al.httpx.Response(503, request=al.httpx.Request("POST", "https://graphql.anilist.co"))
            err_jk_resp = al.httpx.Response(503, request=al.httpx.Request("GET", "https://api.jikan.moe/v4/seasons/2026/spring"))
            with patch.object(al.httpx, "AsyncClient") as mock_http:
                inst = MagicMock()
                inst.__aenter__ = AsyncMock(return_value=inst)
                inst.__aexit__ = AsyncMock(return_value=False)
                inst.post = AsyncMock(return_value=err_al_resp)
                inst.get = AsyncMock(return_value=err_jk_resp)
                mock_http.return_value = inst
                seas_res = await al.fetch_seasonal_intel(2026, "SPRING", page=1)
                assert seas_res == stale_seasonal

    asyncio.run(_run())
