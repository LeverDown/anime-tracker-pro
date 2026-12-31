import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

with patch("redis.Redis.ping", return_value=True):
    import main
    from core.security import create_access_token
    from core.worker import ANILIST_SYNC_CHUNK_SIZE, sync_anilist_collection


class AsyncInMemoryCache:
    def __init__(self):
        self.store = {}

    async def set(self, key, value, ttl=3600):
        self.store[key] = dict(value) if isinstance(value, dict) else value
        return True

    async def get(self, key):
        return self.store.get(key)

    def get_sync(self, key):
        return None


def _mock_user_db(username: str):
    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    query.filter.return_value = query
    query.first.return_value = (username,)
    return session


def test_sync_preview_requires_username_and_returns_profile():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "AppUser"})

    with (
        patch("utils.cache_manager.cache.get_sync", return_value=None),
        patch("database.get_db") as mock_get_db,
        patch(
            "main.al.fetch_anilist_user_preview",
            new=AsyncMock(
                return_value={
                    "id": 42,
                    "name": "DifferentAniListHandle",
                    "avatar_url": "https://s4.anilist.co/avatar.jpg",
                    "anime_count": 120,
                    "episodes_watched": 1800,
                }
            ),
        ),
    ):
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("AppUser")
        client.cookies.set("access_token", token)

        res = client.get("/api/sync/anilist/preview", params={"anilist_username": "DifferentAniListHandle"})
        assert res.status_code == 200
        body = res.json()
        assert body["anilist_username"] == "DifferentAniListHandle"
        assert body["anime_count"] == 120
        assert body["episodes_watched"] == 1800


def test_sync_post_requires_explicit_handle_confirmation_and_enqueues_job():
    client = TestClient(main.app)
    main.limiter.enabled = False
    token = create_access_token(data={"sub": "AppUser"})
    mem_cache = AsyncInMemoryCache()

    with (
        patch("main.cache", mem_cache),
        patch("utils.cache_manager.cache", mem_cache),
        patch("database.get_db") as mock_get_db,
        patch("main.db.set_anilist_username", return_value="MyAniListHandle") as mock_set_handle,
        patch.object(main.app.state, "arq_pool", create=True) as mock_pool,
    ):
        mock_pool.enqueue_job = AsyncMock()
        mock_get_db.return_value.__enter__.return_value = _mock_user_db("AppUser")
        client.cookies.set("access_token", token)

        # Missing handle -> 400
        r1 = client.post("/api/sync/anilist", json={"anilist_username": "  ", "confirm": True})
        assert r1.status_code == 400

        # Missing preview confirmation -> 400
        r2 = client.post("/api/sync/anilist", json={"anilist_username": "MyAniListHandle", "confirm": False})
        assert r2.status_code == 400

        # Valid confirmed request -> 202 queued
        r3 = client.post("/api/sync/anilist", json={"anilist_username": "MyAniListHandle", "confirm": True})
        assert r3.status_code == 202
        data = r3.json()
        assert data["status"] == "queued"
        assert data["anilist_username"] == "MyAniListHandle"
        job_id = data["job_id"]
        mock_set_handle.assert_called_once_with("AppUser", "MyAniListHandle")
        mock_pool.enqueue_job.assert_awaited_once()

        # Status endpoint returns queued job for owner, 403 for another user
        s1 = client.get(f"/api/sync/anilist/status/{job_id}")
        assert s1.status_code == 200
        assert s1.json()["status"] == "queued"

        mock_get_db.return_value.__enter__.return_value = _mock_user_db("OtherUser")
        client.cookies.set("access_token", create_access_token(data={"sub": "OtherUser"}))
        s2 = client.get(f"/api/sync/anilist/status/{job_id}")
        assert s2.status_code == 403


def test_worker_sync_anilist_collection_chunks_large_lists_and_handles_failures():
    mem_cache = AsyncInMemoryCache()
    total_items = (ANILIST_SYNC_CHUNK_SIZE * 2) + 50
    sample_list = [
        {"anilist_id": 1000 + i, "mal_id": 2000 + i, "status": "Watching", "progress": 1}
        for i in range(total_items)
    ]

    mock_redis = MagicMock()
    mock_redis.enqueue_job = AsyncMock()
    chunk_sizes = []

    def fake_batch_import(username, chunk):
        chunk_sizes.append(len(chunk))
        return {"inserted": len(chunk) - 1, "updated": 1, "failed": 0}

    with (
        patch("utils.cache_manager.cache", mem_cache),
        patch("anilist.fetch_anilist_user_list", new=AsyncMock(return_value=sample_list)),
        patch("database.batch_import_anime", side_effect=fake_batch_import),
    ):
        res = asyncio.run(sync_anilist_collection({"redis": mock_redis}, "job123", "AppUser", "AniHandle"))

    assert chunk_sizes == [ANILIST_SYNC_CHUNK_SIZE, ANILIST_SYNC_CHUNK_SIZE, 50]
    assert res["status"] == "succeeded"
    assert res["total"] == total_items
    assert res["processed"] == total_items
    assert res["updated"] == 3
    assert res["inserted"] == total_items - 3
    assert mem_cache.store["sync_job:job123"]["status"] == "succeeded"

    # Failure case when AniList user fetch returns None
    with (
        patch("utils.cache_manager.cache", mem_cache),
        patch("anilist.fetch_anilist_user_list", new=AsyncMock(return_value=None)),
    ):
        fail_res = asyncio.run(sync_anilist_collection({"redis": mock_redis}, "job_fail", "AppUser", "GhostUser"))

    assert fail_res["status"] == "failed"
    assert "GhostUser" in fail_res["error"]
