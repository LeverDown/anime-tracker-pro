import pytest
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import AsyncMock, patch, MagicMock

# Import the module to test
from core.worker import check_upcoming_episodes
from database import User, Anime, UserAnimeList

# 1. Pure function test on window logic
def test_airing_window_logic():
    now_unix = int(datetime.now(ZoneInfo("UTC")).timestamp())
    
    # 5 mins ago -> should be ignored (or caught earlier)
    # The logic in worker is: 0 <= airing_at - now_unix <= 900
    
    ep_in_5_mins = {'id': 1, 'id_mal': 10, 'episode': 2, 'airing_at': now_unix + 300, 'title_romaji': 'Test', 'cover_image': ''}
    ep_in_20_mins = {'id': 2, 'id_mal': 20, 'episode': 2, 'airing_at': now_unix + 1200, 'title_romaji': 'Test 2', 'cover_image': ''}
    ep_past = {'id': 3, 'id_mal': 30, 'episode': 2, 'airing_at': now_unix - 100, 'title_romaji': 'Test 3', 'cover_image': ''}

    schedule = [ep_in_5_mins, ep_in_20_mins, ep_past]
    
    airing_episodes = []
    for ep in schedule:
        if 0 <= ep['airing_at'] - now_unix <= 900:
            airing_episodes.append(ep)
            
    assert len(airing_episodes) == 1
    assert airing_episodes[0]['id'] == 1


def _make_mock_redis(dedup_results, publish_side_effect=None):
    mock_redis = MagicMock()
    mock_dedup_pipeline = MagicMock()
    mock_dedup_pipeline.execute = AsyncMock(return_value=dedup_results)
    mock_publish_pipeline = MagicMock()
    mock_publish_pipeline.execute = AsyncMock(side_effect=publish_side_effect)
    mock_redis.pipeline = MagicMock(side_effect=[mock_dedup_pipeline, mock_publish_pipeline])
    mock_redis.delete = AsyncMock()
    return mock_redis, mock_dedup_pipeline, mock_publish_pipeline


# 2. Integration-style test for worker logic
def test_check_upcoming_episodes_single_alert():
    now_unix = int(datetime.now(ZoneInfo("UTC")).timestamp())

    raw_anilist_schedule = [
        {
            "airingAt": now_unix + 600,
            "episode": 12,
            "media": {
                "id": 123,
                "idMal": 456,
                "title": {"romaji": "Anime A", "english": "Anime A"},
                "coverImage": {"extraLarge": "img.jpg"},
            },
        }
    ]

    mock_session = MagicMock()
    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__.return_value = mock_session

    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.join.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.union.return_value = mock_query
    mock_query.all.return_value = [("test_user", 123, 456)]

    mock_redis, mock_dedup_pipeline, mock_publish_pipeline = _make_mock_redis([True])
    ctx = {"redis": mock_redis}

    with (
        patch("database.get_db", return_value=mock_db_ctx),
        patch("anilist.fetch_from_anilist", new=AsyncMock(return_value=raw_anilist_schedule)),
    ):
        asyncio.run(check_upcoming_episodes(ctx))

    mock_dedup_pipeline.set.assert_called_once_with("alert_sent:test_user:123:12", "1", nx=True, ex=3600)
    assert mock_publish_pipeline.publish.call_count == 1
    mock_publish_pipeline.execute.assert_awaited_once()

    # Simulate overlapping cron run where SETNX returns False
    mock_redis2, _, mock_publish_pipeline2 = _make_mock_redis([False])

    with (
        patch("database.get_db", return_value=mock_db_ctx),
        patch("anilist.fetch_from_anilist", new=AsyncMock(return_value=raw_anilist_schedule)),
    ):
        asyncio.run(check_upcoming_episodes({"redis": mock_redis2}))

    mock_publish_pipeline2.publish.assert_not_called()
    mock_publish_pipeline2.execute.assert_not_awaited()


def test_check_upcoming_episodes_ignores_null_ids_and_respects_status_and_publish_failure():
    now_unix = int(datetime.now(ZoneInfo("UTC")).timestamp())

    # Airing episode has id=123, id_mal=None
    raw_anilist_schedule = [
        {
            "airingAt": now_unix + 300,
            "episode": 4,
            "media": {
                "id": 123,
                "idMal": None,
                "title": {"romaji": "NoMalAnime", "english": "NoMalAnime"},
                "coverImage": {"extraLarge": "img.jpg"},
            },
        }
    ]

    mock_session = MagicMock()
    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__.return_value = mock_session

    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.join.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.union.return_value = mock_query
    mock_query.all.return_value = [
        ("unrelated_null_mal_user", 999, None),
        ("real_watcher", 123, None),
    ]

    mock_redis, mock_dedup_pipeline, _ = _make_mock_redis(
        [True],
        publish_side_effect=ConnectionError("Redis publish failed"),
    )

    with (
        patch("database.get_db", return_value=mock_db_ctx),
        patch("anilist.fetch_from_anilist", new=AsyncMock(return_value=raw_anilist_schedule)),
    ):
        with pytest.raises(ConnectionError):
            asyncio.run(check_upcoming_episodes({"redis": mock_redis}))

    # Only real_watcher matched (unrelated_null_mal_user was NOT alerted via None == None)
    mock_dedup_pipeline.set.assert_called_once_with("alert_sent:real_watcher:123:4", "1", nx=True, ex=3600)
    # Publish failed -> claimed dedup key was deleted so next run retries
    mock_redis.delete.assert_awaited_once_with("alert_sent:real_watcher:123:4")


def test_check_upcoming_episodes_status_filter_and_midnight_window():
    from datetime import timedelta
    from core.worker import ALERT_ELIGIBLE_STATUSES
    from utils.schedule_utils import AniListFetchError

    assert set(ALERT_ELIGIBLE_STATUSES) == {"Watching", "Plan to Watch"}

    midnight_now = datetime(2026, 12, 31, 23, 55, 0, tzinfo=ZoneInfo("UTC"))
    now_unix = int(midnight_now.timestamp())
    tomorrow_ep_unix = int((midnight_now + timedelta(minutes=10)).timestamp())

    # 1. Verify SQL query explicitly filters by ALERT_ELIGIBLE_STATUSES and non-null IDs
    captured_filters = []
    mock_session = MagicMock()
    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__.return_value = mock_session

    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.join.return_value = mock_query

    def capture_filter(*exprs):
        for e in exprs:
            captured_filters.append(str(e.compile(compile_kwargs={"literal_binds": True})))
        return mock_query

    mock_query.filter.side_effect = capture_filter
    mock_query.union.return_value = mock_query
    mock_query.all.return_value = [
        ("u_watch", 777, None),
        ("u_plan", 777, None),
    ]

    # Case A: Direct AniList window query spans UTC midnight
    mock_window_fetch = AsyncMock(
        return_value=[
            {
                "airingAt": tomorrow_ep_unix,
                "episode": 7,
                "media": {
                    "id": 777,
                    "idMal": None,
                    "title": {"romaji": "Airing Show", "english": "Airing Show"},
                    "coverImage": {"extraLarge": "c.jpg"},
                },
            }
        ]
    )
    mock_redis_a, mock_dedup_a, mock_pub_a = _make_mock_redis([True, True])

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return midnight_now if tz else midnight_now.replace(tzinfo=None)

    with (
        patch("core.worker.datetime", FrozenDatetime),
        patch("database.get_db", return_value=mock_db_ctx),
        patch("anilist.fetch_from_anilist", new=mock_window_fetch),
    ):
        asyncio.run(check_upcoming_episodes({"redis": mock_redis_a}))

    mock_window_fetch.assert_awaited_once_with(now_unix - 1, now_unix + 901)
    assert any("user_anime_list.status IN ('Watching', 'Plan to Watch')" in sql for sql in captured_filters)
    assert any("anime.anilist_id IS NOT NULL" in sql for sql in captured_filters)
    set_keys_a = {call.args[0] for call in mock_dedup_a.set.call_args_list}
    assert set_keys_a == {
        "alert_sent:u_watch:777:7",
        "alert_sent:u_plan:777:7",
    }
    mock_pub_a.execute.assert_awaited_once()

    # Case B: Fallback schedule query also spans both Thursday and Friday across midnight
    fallback_mock = AsyncMock(
        side_effect=[
            [],  # thursday
            [
                {
                    "id": 777,
                    "id_mal": None,
                    "episode": 7,
                    "airing_at": tomorrow_ep_unix,
                    "title_romaji": "Airing Show",
                    "cover_image": "c.jpg",
                }
            ],  # friday
        ]
    )
    mock_redis_b, mock_dedup_b, _ = _make_mock_redis([True, True])

    with (
        patch("core.worker.datetime", FrozenDatetime),
        patch("database.get_db", return_value=mock_db_ctx),
        patch("anilist.fetch_from_anilist", new=AsyncMock(side_effect=AniListFetchError("down"))),
        patch("anilist.fetch_airing_schedule", new=fallback_mock),
    ):
        asyncio.run(check_upcoming_episodes({"redis": mock_redis_b}))

    assert [call.args for call in fallback_mock.await_args_list] == [
        ("thursday", "UTC"),
        ("friday", "UTC"),
    ]
    assert {call.args[0] for call in mock_dedup_b.set.call_args_list} == set_keys_a


def test_worker_settings_disables_retained_results_for_debounced_jobs():
    from arq.worker import Function
    from core.worker import WorkerSettings

    by_name = {
        (fn.name if isinstance(fn, Function) else fn.__name__): fn
        for fn in WorkerSettings.functions
    }

    for job_name in ("compute_user_genre_weights", "fetch_missing_metadata", "sync_anilist_collection"):
        fn = by_name[job_name]
        assert isinstance(fn, Function)
        assert fn.keep_result_s == 0
    assert WorkerSettings.max_tries == 5


def test_compute_user_genre_weights_reruns_when_dirty_flag_set_during_execution():
    from types import SimpleNamespace
    from core.worker import compute_user_genre_weights, dirty_flag_key

    mock_redis = AsyncMock()
    expected_dirty_key = dirty_flag_key("compute_weights", "Alice")
    # Pass 1 ends: dirty flag was set again during run -> True ("1"). Pass 2 ends: clean -> None.
    mock_redis.get.side_effect = [b"1", None]

    first_snapshot = [SimpleNamespace(status="Completed", drop_reason=None, score=10.0, genres="Action")]
    second_snapshot = [
        SimpleNamespace(status="Completed", drop_reason=None, score=10.0, genres="Action"),
        SimpleNamespace(status="Watching", drop_reason=None, score=5.0, genres="Drama"),
    ]

    mock_session = MagicMock()
    mock_db_ctx = MagicMock()
    mock_db_ctx.__enter__.return_value = mock_session

    mock_cache = AsyncMock()

    with (
        patch("database.get_user_anime", side_effect=[first_snapshot, second_snapshot]) as mock_get_anime,
        patch("database.get_db", return_value=mock_db_ctx),
        patch("utils.cache_manager.cache", mock_cache),
    ):
        res = asyncio.run(
            compute_user_genre_weights({"redis": mock_redis, "job_id": "j1", "job_try": 1}, "Alice")
        )

    assert res["status"] == "success"
    assert res["genres_indexed"] == 2
    assert mock_get_anime.call_count == 2
    assert mock_redis.delete.await_count == 2
    mock_redis.delete.assert_any_await(expected_dirty_key)


def test_worker_jobs_raise_arq_retry_with_bounded_backoff_on_transient_error():
    from arq import Retry
    from sqlalchemy.exc import OperationalError
    from core.worker import compute_user_genre_weights, compute_retry_backoff, fetch_missing_metadata

    assert compute_retry_backoff(1) == 5
    assert compute_retry_backoff(2) == 10
    assert compute_retry_backoff(3) == 20
    assert compute_retry_backoff(10) == 60

    transient_err = OperationalError("SELECT 1", {}, Exception("connection reset"))

    with patch("database.get_user_anime", side_effect=transient_err):
        with pytest.raises(Retry) as exc_info:
            asyncio.run(compute_user_genre_weights({"redis": None, "job_id": "j2", "job_try": 3}, "Alice"))
        assert exc_info.value.defer_score == 20_000

    with patch("database.get_db", side_effect=transient_err):
        with pytest.raises(Retry) as exc_info:
            asyncio.run(fetch_missing_metadata({"redis": None, "job_id": "j3", "job_try": 10}, "Alice"))
        assert exc_info.value.defer_score == 60_000


def test_enqueue_debounced_job_and_save_collection_tolerate_enqueue_failures(caplog):
    from fastapi.testclient import TestClient
    import main
    from core.worker import enqueue_debounced_job

    broken_pool = MagicMock()
    broken_pool.set = AsyncMock()
    broken_pool.enqueue_job = AsyncMock(side_effect=ConnectionError("Redis down"))

    res = asyncio.run(
        enqueue_debounced_job(
            broken_pool,
            "compute_user_genre_weights",
            "Alice",
            job_id_prefix="compute_weights",
            defer_by=10,
        )
    )
    assert res is None
    assert "Failed to enqueue compute_user_genre_weights" in caplog.text

    app = main.app
    app.dependency_overrides[main.get_current_user] = lambda: "Alice"
    try:
        with (
            patch.object(main.app.state, "arq_pool", broken_pool, create=True),
            patch("database.save_anime_to_db", return_value=True) as mock_save,
            patch.object(main, "_resolve_server_catalog_metadata", new=AsyncMock(return_value={
                "anilist_id": 100,
                "mal_id": 200,
                "title": "Test Anime",
                "image_url": "https://s4.anilist.co/test.jpg",
                "episodes": 12,
                "genres": ["Action"],
            })),
            patch("core.series_grouper.enrich_anime_series", new=AsyncMock(return_value=None)),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/collection",
                json={"username": "Alice", "anilist_id": 100, "status": "Watching"},
            )
        assert resp.status_code == 200
        assert resp.json()["message"] == "Saved to collection"
        mock_save.assert_called_once()
    finally:
        app.dependency_overrides.clear()


def test_get_current_anilist_season_matches_quarterly_calendar():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from core.worker import get_current_anilist_season

    expected = {
        1: (2026, "WINTER"),
        2: (2026, "WINTER"),
        3: (2026, "WINTER"),
        4: (2026, "SPRING"),
        5: (2026, "SPRING"),
        6: (2026, "SPRING"),
        7: (2026, "SUMMER"),
        8: (2026, "SUMMER"),
        9: (2026, "SUMMER"),
        10: (2026, "FALL"),
        11: (2026, "FALL"),
        12: (2026, "FALL"),
    }
    for month, exp in expected.items():
        dt = datetime(2026, month, 15, 12, 0, tzinfo=ZoneInfo("UTC"))
        assert get_current_anilist_season(dt) == exp
