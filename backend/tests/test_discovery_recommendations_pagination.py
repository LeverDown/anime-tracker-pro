import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import anilist as al
    import main


class _InMemoryAsyncCache:
    def __init__(self):
        self.store = {}
        self.keys_seen = []

    async def get(self, key):
        self.keys_seen.append(("get", key))
        return self.store.get(key)

    async def set(self, key, value, ttl=3600):
        self.keys_seen.append(("set", key))
        self.store[key] = value
        return True


def _make_graphql_media(al_id: int, mal_id: int, title: str, score: int = 85, genres=None, relations=None):
    return {
        "id": al_id,
        "idMal": mal_id,
        "title": {"english": title, "romaji": title},
        "coverImage": {"extraLarge": f"https://cdn.example/{al_id}.jpg"},
        "averageScore": score,
        "episodes": 12,
        "genres": genres or ["Action"],
        "description": "Synopsis",
        "tags": [{"name": "Action", "rank": 90}],
        "studios": {"nodes": [{"name": "Studio A"}]},
        "trailer": None,
        "relations": {"edges": relations or []},
    }


def test_fetch_anilist_cache_key_includes_per_page_and_all_inputs_and_fetches_relations():
    mem_cache = _InMemoryAsyncCache()
    sent_payloads = []

    class _FakeHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            sent_payloads.append(json)
            variables = json["variables"]
            per_page = variables["perPage"]
            page = variables["page"]
            media = [
                _make_graphql_media(
                    al_id=page * 100 + i,
                    mal_id=page * 1000 + i,
                    title=f"Show {page}-{i}",
                    relations=[
                        {
                            "relationType": "PREQUEL",
                            "node": {"id": 9000 + i, "idMal": 99000 + i, "type": "ANIME"},
                        }
                    ],
                )
                for i in range(per_page)
            ]
            resp = MagicMock(status_code=200, headers={})
            resp.raise_for_status = MagicMock()
            resp.json.return_value = {
                "data": {
                    "Page": {
                        "pageInfo": {"total": 200, "lastPage": 10, "hasNextPage": True},
                        "media": media,
                    }
                }
            }
            return resp

    fake_limiter = MagicMock()
    fake_limiter.acquire = AsyncMock()
    fake_limiter.update_limits = AsyncMock()

    async def _run():
        with patch.object(al, "cache", mem_cache), \
             patch.object(al, "anilist_limiter", fake_limiter), \
             patch.object(al.httpx, "AsyncClient", lambda *a, **kw: _FakeHttpClient()):
            res_10, _ = await al.fetch_anilist(mode="top", query="hero", genres=["Action"], page=1, perPage=10)
            res_25, _ = await al.fetch_anilist(mode="top", query="hero", genres=["Action"], page=1, perPage=25)
            # Same inputs -> served from cache without another HTTP POST
            res_25_cached, _ = await al.fetch_anilist(mode="top", query="hero", genres=["Action"], page=1, perPage=25)
            # Different genre -> cache miss
            await al.fetch_anilist(mode="top", query="hero", genres=["Drama"], page=1, perPage=25)

            assert len(res_10) == 10
            assert len(res_25) == 25
            assert len(res_25_cached) == 25
            assert len(res_10[0]["relations"]) == 1
            assert res_10[0]["relations"][0]["relationType"] == "PREQUEL"
            assert res_10[0]["relations"][0]["node"]["id"] == 9000

    asyncio.run(_run())
    assert len(sent_payloads) == 3  # perPage=10, perPage=25, Drama perPage=25 (hit cache on 2nd perPage=25)
    assert "relations" in sent_payloads[0]["query"]


def test_fetch_anilist_top_restores_cache_read_across_all_inputs():
    mem_cache = _InMemoryAsyncCache()
    http_calls = []

    class _FakeTopClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            http_calls.append(json["variables"])
            resp = MagicMock(status_code=200, headers={})
            resp.raise_for_status = MagicMock()
            resp.json.return_value = {
                "data": {
                    "Page": {
                        "pageInfo": {"hasNextPage": False, "lastPage": 1, "total": 1},
                        "media": [
                            {
                                "id": 10,
                                "idMal": 20,
                                "title": {"english": "Top Show", "romaji": "Top Show"},
                                "coverImage": {"extraLarge": "https://cdn.example/10.jpg"},
                                "averageScore": 92,
                                "popularity": 50000,
                                "episodes": 24,
                                "genres": ["Action"],
                                "format": "TV",
                                "season": "SPRING",
                                "seasonYear": 2025,
                                "status": "FINISHED",
                                "description": "Great show",
                            }
                        ],
                    }
                }
            }
            return resp

    fake_limiter = MagicMock()
    fake_limiter.acquire = AsyncMock()
    fake_limiter.update_limits = AsyncMock()

    async def _run():
        with patch.object(al, "cache", mem_cache), \
             patch.object(al, "anilist_limiter", fake_limiter), \
             patch.object(al.httpx, "AsyncClient", lambda *a, **kw: _FakeTopClient()):
            first, info1 = await al.fetch_anilist_top(page=1, perPage=20, genre="Action", year=2025)
            second, info2 = await al.fetch_anilist_top(page=1, perPage=20, genre="Action", year=2025)
            # Different perPage -> cache miss
            await al.fetch_anilist_top(page=1, perPage=10, genre="Action", year=2025)

            assert len(first) == 1
            assert second == first
            assert info2 == info1

    asyncio.run(_run())
    assert len(http_calls) == 2


def test_recommendations_builds_50_item_pages_filters_unwatched_prequels_and_computes_pagination():
    fetch_calls = []

    def _entry(al_id, mal_id, score=8.0, genres=None, relations=None):
        return {
            "mal_id": mal_id,
            "idMal": mal_id,
            "idAniList": al_id,
            "aid": f"anilist_{al_id}",
            "title": f"Anime {al_id}",
            "score": score,
            "genres": [{"name": g} for g in (genres or ["Action"])],
            "tags": ["Action"],
            "relations": relations or [],
        }

    # Build 2 pages (75 items total) with page 2 having hasNextPage=False
    page1_items = [
        _entry(1, 1001, score=9.0),  # Keep
        # Sequel whose ANIME prequel (777) is NOT watched -> filtered out!
        _entry(
            2,
            1002,
            score=9.5,
            relations=[{"relationType": "PREQUEL", "node": {"id": 777, "idMal": 7770, "type": "ANIME"}}],
        ),
        # Sequel whose ANIME prequel (500) IS watched -> kept!
        _entry(
            3,
            1003,
            score=8.8,
            relations=[{"relationType": "PREQUEL", "node": {"id": 500, "idMal": 5000, "type": "ANIME"}}],
        ),
        # Manga prequel only -> NOT filtered out
        _entry(
            4,
            1004,
            score=8.7,
            relations=[{"relationType": "PREQUEL", "node": {"id": 888, "idMal": None, "type": "MANGA"}}],
        ),
    ] + [_entry(10 + i, 1010 + i, score=7.5) for i in range(46)]  # Total 50 on page 1

    page2_items = [_entry(200 + i, 2000 + i, score=7.0) for i in range(25)]  # 25 on page 2

    async def fake_fetch_anilist(query=None, mode="search", genres=None, page=1, perPage=50):
        fetch_calls.append({"mode": mode, "page": page, "perPage": perPage, "genres": genres})
        assert perPage <= 50, f"perPage exceeded AniList max 50: {perPage}"
        if page == 1:
            return page1_items, {"total": 75, "lastPage": 2, "hasNextPage": True}
        if page == 2:
            return page2_items, {"total": 75, "lastPage": 2, "hasNextPage": False}
        return [], {"total": 0, "lastPage": 0, "hasNextPage": False}

    client = TestClient(main.app)
    main.app.dependency_overrides[main.get_current_user] = lambda: "alice"
    try:
        with patch.object(main.cache, "get", AsyncMock(return_value={"Action": 5.0})), \
             patch.object(main, "_fetch_user_anime_ids_sync", return_value={500}), \
             patch.object(main.al, "fetch_anilist", side_effect=fake_fetch_anilist), \
             patch.object(main.limiter, "enabled", False):
            # Page 1: 74 surviving items -> lastPage=2, hasNextPage=True
            r1 = client.get("/api/anime/recommendations?username=alice&page=1&perPage=50")
            assert r1.status_code == 200
            b1 = r1.json()
            assert [c["page"] for c in fetch_calls] == [1, 2]
            assert all(c["perPage"] == 50 for c in fetch_calls)
            returned_ids = {item["idAniList"] for item in b1["data"]}
            assert 2 not in returned_ids  # Filtered due to unwatched prequel 777
            assert 3 in returned_ids
            assert 4 in returned_ids
            assert b1["pageInfo"] == {"total": 74, "lastPage": 2, "hasNextPage": True}

            # Page 2: remaining 24 items -> lastPage=2, hasNextPage=False (never hardcoded 1000/50/True!)
            fetch_calls.clear()
            r2 = client.get("/api/anime/recommendations?username=alice&page=2&perPage=50")
            assert r2.status_code == 200
            b2 = r2.json()
            assert len(b2["data"]) == 24
            assert b2["pageInfo"] == {"total": 74, "lastPage": 2, "hasNextPage": False}

            # Beyond pool empty upstream -> computes 0 pagination instead of hardcoded 1000/50/True
            r4 = client.get("/api/anime/recommendations?username=alice&page=4&perPage=50")
            assert r4.status_code == 200
            b4 = r4.json()
            assert b4["data"] == []
            assert b4["pageInfo"] == {"total": 0, "lastPage": 0, "hasNextPage": False}
    finally:
        main.app.dependency_overrides.clear()
