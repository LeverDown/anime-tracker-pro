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


# 2. Integration-style test for worker logic
@pytest.mark.asyncio
@patch('core.worker.get_db')
@patch('core.worker.fetch_airing_schedule')
async def test_check_upcoming_episodes_single_alert(mock_fetch_schedule, mock_get_db):
    now_unix = int(datetime.now(ZoneInfo("UTC")).timestamp())
    
    # Mock the schedule to return one episode airing in 10 minutes
    mock_fetch_schedule.return_value = [
        {
            'id': 123, 
            'id_mal': 456, 
            'episode': 12, 
            'airing_at': now_unix + 600, 
            'title_romaji': 'Anime A', 
            'cover_image': 'img.jpg'
        }
    ]
    
    # Mock the database session and the UNION query results
    mock_session = MagicMock()
    mock_get_db.return_value.__enter__.return_value = mock_session
    
    # We mock the chained query calls. Since tracking_users is resolved via:
    # session.query(...).join(...).filter(...).union(...).all()
    # It's easiest to mock the final return value of .all()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    mock_query.join.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.union.return_value = mock_query
    
    # Return one user tracking this anime
    # Format matches (UserAnimeList.user_id, Anime.anilist_id, Anime.mal_id)
    mock_query.all.return_value = [("test_user", 123, 456)]
    
    # Mock Redis and pipelines
    mock_redis = AsyncMock()
    mock_dedup_pipeline = AsyncMock()
    mock_publish_pipeline = AsyncMock()
    
    # Configure pipeline() to return our dedup and publish pipelines in order
    mock_redis.pipeline.side_effect = [mock_dedup_pipeline, mock_publish_pipeline]
    
    # Simulate SETNX returning True (1) meaning the key was successfully set
    mock_dedup_pipeline.execute.return_value = [True]
    
    ctx = {'redis': mock_redis}
    
    await check_upcoming_episodes(ctx)
    
    # Verify SETNX was called with the correct key and parameters
    mock_dedup_pipeline.set.assert_called_once_with("alert_sent:test_user:123:12", "1", nx=True, ex=3600)
    
    # Verify publish was called once
    assert mock_publish_pipeline.publish.call_count == 1
    mock_publish_pipeline.execute.assert_called_once()
    
    # Now simulate the cron job running again immediately (race condition / overlapping run)
    mock_redis.pipeline.side_effect = [mock_dedup_pipeline, mock_publish_pipeline]
    # SETNX now returns False (0) because the key exists
    mock_dedup_pipeline.execute.return_value = [False]
    mock_publish_pipeline.publish.reset_mock()
    mock_publish_pipeline.execute.reset_mock()
    
    await check_upcoming_episodes(ctx)
    
    # Verify publish is NOT called this time
    mock_publish_pipeline.publish.assert_not_called()
    mock_publish_pipeline.execute.assert_not_called()
