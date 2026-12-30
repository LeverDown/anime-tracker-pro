import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

with patch("redis.Redis.ping", return_value=True):
    from core.series_grouper import (
        _compute_canonical_name,
        backpropagate_series_name,
        derive_series_name,
        resolve_series_chain,
    )


def test_compute_canonical_name_common_prefix():
    titles = [
        "Attack on Titan",
        "Attack on Titan Season 2",
        "Attack on Titan: The Final Season",
    ]
    assert _compute_canonical_name(titles) == "Attack On Titan"


def test_compute_canonical_name_handles_colon_suffix_on_sequel():
    titles = [
        "JUJUTSU KAISEN",
        "JUJUTSU KAISEN Season 2",
        "JUJUTSU KAISEN: The Culling Game",
    ]
    assert _compute_canonical_name(titles) == "Jujutsu Kaisen"


def test_compute_canonical_name_fallback_to_earliest():
    titles = ["Bakemonogatari", "Nisemonogatari"]
    assert _compute_canonical_name(titles) == "Bakemonogatari"


def test_resolve_series_chain_ignores_non_stackable_seed():
    series_name, chain_ids = asyncio.run(
        resolve_series_chain(
            48561,
            seed_title="JUJUTSU KAISEN 0",
            seed_format="MOVIE",
            seed_year=2021,
        )
    )
    assert series_name is None
    assert chain_ids == []


@patch("core.series_grouper.cache")
@patch("core.series_grouper.fetch_anilist_relations")
def test_resolve_series_chain_order_independent_and_filters_movies(
    mock_fetch_relations,
    mock_cache,
):
    mock_cache.get = AsyncMock(return_value=None)
    mock_cache.set = AsyncMock()

    relations_by_id = {
        40748: [
            {
                "relation": "SEQUEL",
                "idMal": 51009,
                "type": "anime",
                "format": "TV",
                "seasonYear": 2023,
                "title_english": "JUJUTSU KAISEN Season 2",
                "title_romaji": "Jujutsu Kaisen 2nd Season",
            },
            {
                "relation": "PREQUEL",
                "idMal": 48561,
                "type": "anime",
                "format": "MOVIE",
                "seasonYear": 2021,
                "title_english": "JUJUTSU KAISEN 0",
                "title_romaji": "Jujutsu Kaisen 0 Movie",
            },
        ],
        51009: [
            {
                "relation": "PREQUEL",
                "idMal": 40748,
                "type": "anime",
                "format": "TV",
                "seasonYear": 2020,
                "title_english": "JUJUTSU KAISEN",
                "title_romaji": "Jujutsu Kaisen",
            },
        ],
    }
    mock_fetch_relations.side_effect = lambda mal_id: relations_by_id.get(mal_id, [])

    name_from_s2, ids_from_s2 = asyncio.run(
        resolve_series_chain(
            51009,
            seed_title="JUJUTSU KAISEN Season 2",
            seed_format="TV",
            seed_year=2023,
        )
    )
    name_from_s1, ids_from_s1 = asyncio.run(
        resolve_series_chain(
            40748,
            seed_title="JUJUTSU KAISEN",
            seed_format="TV",
            seed_year=2020,
        )
    )

    assert name_from_s2 == "Jujutsu Kaisen"
    assert name_from_s1 == "Jujutsu Kaisen"
    assert ids_from_s2 == [40748, 51009]
    assert ids_from_s1 == [40748, 51009]
    assert 48561 not in ids_from_s2


@patch("core.series_grouper.cache")
@patch("core.series_grouper.fetch_anilist_relations")
def test_derive_series_name_standalone_returns_none(mock_fetch_relations, mock_cache):
    mock_cache.get = AsyncMock(return_value=None)
    mock_cache.set = AsyncMock()
    mock_fetch_relations.return_value = [
        {
            "relation": "SIDE_STORY",
            "idMal": 99999,
            "type": "anime",
            "format": "OVA",
            "seasonYear": 2021,
            "title_english": "Standalone OVA",
            "title_romaji": "Standalone OVA",
        }
    ]

    result = asyncio.run(derive_series_name(12345, seed_title="Standalone TV", seed_format="TV"))
    assert result is None
    mock_cache.set.assert_awaited_once_with("series_name:v3:12345", "__STANDALONE__", ttl=86400)


@patch("anilist.cache")
@patch("anilist.anilist_limiter")
def test_fetch_anilist_relations_includes_format_and_season_year(mock_limiter, mock_cache):
    from anilist import fetch_anilist_relations

    mock_cache.get = AsyncMock(return_value=None)
    mock_cache.set = AsyncMock()
    mock_limiter.acquire = AsyncMock()
    mock_limiter.update_limits = AsyncMock()

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {}
    mock_response.json.return_value = {
        "data": {
            "Media": {
                "relations": {
                    "edges": [
                        {
                            "relationType": "SEQUEL",
                            "node": {
                                "id": 145064,
                                "idMal": 51009,
                                "title": {"english": "JUJUTSU KAISEN Season 2", "romaji": "Jujutsu Kaisen 2nd Season"},
                                "type": "ANIME",
                                "format": "TV",
                                "seasonYear": 2023,
                            },
                        }
                    ]
                }
            }
        }
    }

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.post = AsyncMock(return_value=mock_response)

    with patch("anilist.httpx.AsyncClient", return_value=mock_client):
        edges = asyncio.run(fetch_anilist_relations(40748))

    assert len(edges) == 1
    assert edges[0]["format"] == "TV"
    assert edges[0]["seasonYear"] == 2023
    assert edges[0]["idMal"] == 51009


def test_backpropagate_series_name_executes_bulk_update():
    mock_session = MagicMock()
    mock_session.execute.return_value.rowcount = 2

    updated = backpropagate_series_name(mock_session, [40748, 51009], "Jujutsu Kaisen")
    assert updated == 2
    mock_session.execute.assert_called_once()


@patch("database.get_db")
def test_get_user_anime_prefers_user_series_name_override(mock_get_db):
    import database as db

    rows = [
        SimpleNamespace(
            user_id="alice",
            status="Completed",
            score=9.0,
            episodes_watched=24,
            seasons_json=None,
            coop_friend_username=None,
            drop_reason=None,
            review="",
            custom_tags=None,
            private_notes=None,
            score_story=None,
            score_art=None,
            score_sound=None,
            user_series_name="Custom Stack Name",
            anime_series_name="Jujutsu Kaisen",
            anilist_id=113415,
            mal_id=40748,
            genres=[{"name": "Action"}],
            title_english="JUJUTSU KAISEN",
            title_romaji="Jujutsu Kaisen",
            title_native="呪術廻戦",
            image_url="img.jpg",
            episodes=24,
            season_year=2020,
        ),
        SimpleNamespace(
            user_id="alice",
            status="Completed",
            score=9.0,
            episodes_watched=23,
            seasons_json=None,
            coop_friend_username=None,
            drop_reason=None,
            review="",
            custom_tags=None,
            private_notes=None,
            score_story=None,
            score_art=None,
            score_sound=None,
            user_series_name=None,
            anime_series_name="Jujutsu Kaisen",
            anilist_id=145064,
            mal_id=51009,
            genres=[{"name": "Action"}],
            title_english="JUJUTSU KAISEN Season 2",
            title_romaji="Jujutsu Kaisen 2nd Season",
            title_native="呪術廻戦 懐玉・玉折／渋谷事変",
            image_url="img2.jpg",
            episodes=23,
            season_year=2023,
        ),
    ]

    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.join.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.all.return_value = rows
    mock_query.first.return_value = SimpleNamespace(title_preference="english")
    mock_get_db.return_value.__enter__.return_value = mock_session

    entries = db.get_user_anime("alice", "All")
    assert entries[0].series_name == "Custom Stack Name"
    assert entries[1].series_name == "Jujutsu Kaisen"
