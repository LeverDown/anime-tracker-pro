import os
import asyncio
import json
import sentry_sdk
from datetime import datetime
from arq.connections import RedisSettings

# Initialize Sentry for worker process
SENTRY_DSN = os.getenv("SENTRY_DSN")
if SENTRY_DSN:
    sentry_sdk.init(dsn=SENTRY_DSN)

async def sync_external_library(ctx, username: str, provider: str):
    """
    Background task to sync with external providers (AniList/MAL).
    Offloads high-latency API calls from the main event loop.
    """
    print(f"[WORKER] Starting sync for {username} via {provider}...")
    try:
        # Implementation of external sync logic
        # For now, a mock delay representing API overhead
        await asyncio.sleep(2)
        print(f"[WORKER] Sync completed for {username}")
        return {"status": "success", "username": username}
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return {"status": "error", "message": str(e)}

async def dispatch_notification(ctx, username: str, message: str, anime_id: int):
    """
    Background task for notification distribution.
    DEPRECATED: Notifications were removed during community social module teardown.
    """
    try:
        print(f"[WORKER] Notification distribution is disabled. Recipient: {username}, Message: {message}")
        return True
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return False

async def fetch_missing_metadata(ctx, username: str):
    job_id = ctx.get('job_id')
    job_try = ctx.get('job_try')
    print(f"[Job {job_id}] Starting metadata fetch for {username}. Attempt {job_try}")

    from database import get_db
    from sqlalchemy import text
    from anilist import fetch_anilist_media
    from utils.rate_limiter import anilist_limiter
    import requests
    import time
    from utils.fallback_logger import log_fallback_event

    try:
        with get_db() as session:
            # Query respects the 7-day retry window (Sentinel logic)
            query = text("""
                SELECT a.anilist_id, a.mal_id, a.title_romaji, a.id
                FROM anime a
                JOIN user_anime_list ual ON a.id = ual.anime_id
                WHERE LOWER(ual.user_id) = LOWER(:user_id)
                AND (
                    a.image_url = '' OR a.image_url IS NULL
                    OR a.season_year IS NULL
                    OR (a.mal_id IS NOT NULL AND a.series_name IS NULL)
                )
                AND (a.last_sync_attempt IS NULL OR a.last_sync_attempt < NOW() - INTERVAL '7 days')
            """)
            missing_items = session.execute(query, {'user_id': username}).fetchall()

            if not missing_items:
                print(f"[Job {job_id}] No missing metadata for {username}.")
                return {"status": "success", "processed": 0}

            total_missing = len(missing_items)
            processed_count = 0
            print(f"[Job {job_id}] Found {total_missing} items missing metadata for {username}.")

            update_query = text("""
                UPDATE anime
                SET image_url       = COALESCE(:image_url, image_url),
                    genres          = COALESCE(CAST(:genres AS JSON), genres),
                    episodes        = COALESCE(:episodes, episodes),
                    anilist_id      = COALESCE(:anilist_id, anilist_id),
                    format          = COALESCE(:format, format),
                    title_english   = COALESCE(:title_english, title_english),
                    title_romaji    = COALESCE(:title_romaji, title_romaji),
                    title_native    = COALESCE(:title_native, title_native),
                    title_sort      = COALESCE(:title_sort, title_sort),
                    season_year     = COALESCE(:season_year, season_year),
                    series_name     = COALESCE(:series_name, series_name),
                    last_sync_attempt = :last_sync
                WHERE id = :uuid
            """)

            for row in missing_items:
                anilist_id, mal_id, title_romaji, anime_uuid = row
                img_url = None
                genres_json = None
                fetched_anilist_id = None
                episodes = None
                season_year = None
                media_format = None
                resolved_series_name = None
                title_english = None
                title_native = None
                title_sort = None
                last_sync = None

                try:
                    # 1. AniList Lookup
                    await anilist_limiter.acquire()
                    best_match = await fetch_anilist_media(mal_id if mal_id else anilist_id, is_mal=bool(mal_id))

                    if best_match:
                        img_url = best_match['images']['jpg']['image_url']
                        genres_json = json.dumps(best_match['genres'])
                        fetched_anilist_id = best_match.get('idAniList')
                        episodes = best_match.get('episodes')
                        season_year = best_match.get('year')
                        media_format = best_match.get('type')
                        title_english = best_match.get('title_english')
                        title_native = best_match.get('title_native')
                        if title_english or best_match.get('title_romaji'):
                            from utils.title_utils import compute_sort_title
                            title_sort = compute_sort_title(title_english or best_match.get('title_romaji'))

                        # Derive and back-propagate series_name via relation graph
                        effective_mal_id = mal_id or best_match.get('idMal')
                        if effective_mal_id:
                            try:
                                from core.series_grouper import resolve_series_chain, backpropagate_series_name
                                seed_title = title_english or best_match.get('title_romaji') or title_romaji or ''
                                resolved_series_name, chain_ids = await resolve_series_chain(
                                    effective_mal_id,
                                    seed_title=seed_title,
                                    seed_format=media_format,
                                    seed_year=season_year,
                                )
                                if resolved_series_name and chain_ids:
                                    with session.begin_nested():
                                        backpropagate_series_name(session, chain_ids, resolved_series_name)
                            except Exception as sg_err:
                                print(f"[Job {job_id}] series_grouper failed for {title_romaji}: {sg_err}")

                        # Mark sync attempt so standalones (series_name IS NULL) are not re-polled for 7 days
                        last_sync = datetime.utcnow()
                    else:
                        # 2. Jikan Fallback if AniList fails
                        try:
                            if mal_id:
                                log_fallback_event("fetch_missing_metadata", "no_anilist_match", mal_id=mal_id)
                                r = await asyncio.to_thread(requests.get, f"https://api.jikan.moe/v4/anime/{mal_id}", timeout=10)
                                if r.status_code == 200:
                                    j_data = r.json().get('data', {})
                                    img_url = j_data.get('images', {}).get('jpg', {}).get('large_image_url')
                                    genres_json = json.dumps([{"name": g.get("name")} for g in j_data.get('genres', [])])
                                elif r.status_code == 404:
                                    # Confirmed not found
                                    pass
                                else:
                                    # Network error/Rate limit, don't stamp sentinel
                                    continue
                        except Exception as je:
                            print(f"[Job {job_id}] Jikan fallback failed for {title_romaji}: {je}")
                            continue  # Transient network error, retry next time

                    # If still not found, stamp sentinel
                    if not img_url:
                        last_sync = datetime.utcnow()

                    # Savepoint isolated block for DB constraint safety
                    with session.begin_nested():
                        session.execute(update_query, {
                            "image_url":    img_url,
                            "genres":       genres_json,
                            "episodes":     episodes,
                            "anilist_id":   fetched_anilist_id,
                            "format":       media_format,
                            "title_english": title_english,
                            "title_romaji":  title_romaji,
                            "title_native":  title_native,
                            "title_sort":    title_sort,
                            "season_year":   season_year,
                            "series_name":   resolved_series_name,
                            "last_sync":     last_sync,
                            "uuid":          anime_uuid,
                        })

                    processed_count += 1

                    # Chunk commit every 50 rows
                    if processed_count % 50 == 0:
                        session.commit()

                except Exception as item_error:
                    print(f"[Job {job_id}] Error processing {title_romaji}: {item_error}")
                    # Outer loop continues. DB rollback handled by begin_nested() context manager

            session.commit() # Final commit for any remaining rows
            print(f"[Job {job_id}] Done for {username}. Processed: {processed_count}/{total_missing}")
            return {"status": "success", "processed": processed_count}

    except Exception as e:
        sentry_sdk.capture_exception(e)
        return {"status": "error", "message": str(e)}

async def startup(ctx):
    print("[WORKER] Initializing Distribution Engine...")

async def shutdown(ctx):
    print("[WORKER] Shutting down Distribution Engine...")

import json
from datetime import datetime
from zoneinfo import ZoneInfo
from arq.cron import cron

async def check_upcoming_episodes(ctx):
    print("[WORKER] Checking for upcoming episodes...")
    from database import get_db, UserAnimeList, Anime
    from anilist import fetch_airing_schedule
    
    redis_client = ctx['redis']
    
    # 1. Fetch Global Schedule Once
    user_tz = "UTC"
    try:
        day_name = datetime.now(ZoneInfo(user_tz)).strftime("%A").lower()
        schedule = await fetch_airing_schedule(day_name, user_tz)
    except Exception as e:
        print(f"[WORKER] Failed to fetch global schedule: {e}")
        return
        
    now_unix = int(datetime.now(ZoneInfo("UTC")).timestamp())
    
    # 2. Filter Airing Episodes (Next 15 minutes)
    airing_episodes = []
    anilist_ids = set()
    mal_ids = set()
    
    for ep in schedule:
        if 0 <= ep['airing_at'] - now_unix <= 900:
            airing_episodes.append(ep)
            if ep.get('id'): anilist_ids.add(ep['id'])
            if ep.get('id_mal'): mal_ids.add(ep['id_mal'])
            
    # 3. Short-circuit if no episodes airing
    if not airing_episodes:
        return

    # 4. Single Bulk SQL Query
    with get_db() as session:
        # We use UNION to allow the query planner to leverage the unique indexes on mal_id and anilist_id
        # rather than struggling with an OR condition across both columns.
        query_anilist = session.query(UserAnimeList.user_id, Anime.anilist_id, Anime.mal_id).join(
            Anime, UserAnimeList.anime_id == Anime.id
        ).filter(Anime.anilist_id.in_(anilist_ids)) if anilist_ids else None
        
        query_mal = session.query(UserAnimeList.user_id, Anime.anilist_id, Anime.mal_id).join(
            Anime, UserAnimeList.anime_id == Anime.id
        ).filter(Anime.mal_id.in_(mal_ids)) if mal_ids else None
        
        if query_anilist and query_mal:
            tracking_users = query_anilist.union(query_mal).all()
        elif query_anilist:
            tracking_users = query_anilist.all()
        elif query_mal:
            tracking_users = query_mal.all()
        else:
            tracking_users = []

    if not tracking_users:
        return

    # 5. Redis Dedup Pipeline
    # Batch SETNX to prevent race conditions and reduce round-trips
    dedup_pipeline = redis_client.pipeline()
    alerts_to_check = []
    
    for user_id, a_id, m_id in tracking_users:
        # Find which episode triggered this match
        for ep in airing_episodes:
            if ep.get('id') == a_id or ep.get('id_mal') == m_id:
                dedup_key = f"alert_sent:{user_id}:{ep['id']}:{ep['episode']}"
                alerts_to_check.append({
                    "user_id": user_id,
                    "ep": ep,
                    "dedup_key": dedup_key
                })
                dedup_pipeline.set(dedup_key, "1", nx=True, ex=3600)
                break # Matched the episode for this user's tracking row

    if not alerts_to_check:
        return

    # Execute all SETNX commands in one round-trip
    dedup_results = await dedup_pipeline.execute()
    
    # 6. Publish SSE Events Pipeline
    publish_pipeline = redis_client.pipeline()
    published_count = 0
    
    for alert, was_set in zip(alerts_to_check, dedup_results):
        # was_set is True if NX condition was met (key did not exist)
        if was_set:
            ep = alert["ep"]
            user_id = alert["user_id"]
            print(f"[WORKER] Alerting {user_id} for {ep['title_romaji']} Ep {ep['episode']}")
            channel = f"sse:alerts:{user_id}"
            event_data = {
                "anime_id": ep['id'],
                "title": ep['title_romaji'],
                "episode": ep['episode'],
                "airing_at": ep['airing_at'],
                "cover_image": ep['cover_image']
            }
            publish_pipeline.publish(channel, json.dumps({"event": "airing_alert", "data": event_data}))
            published_count += 1
            
    if published_count > 0:
        await publish_pipeline.execute()

async def refresh_seasonal_cache(ctx):
    """Pure cache-warmer — fetches seasonal data to prime the cache.
    No longer publishes SSE events (Seasonal Intel modal removed).
    """
    print("[WORKER] Warming seasonal cache...")
    now = datetime.now(ZoneInfo("UTC"))
    month = now.month
    if month in [12, 1, 2]: season = "WINTER"
    elif month in [3, 4, 5]: season = "SPRING"
    elif month in [6, 7, 8]: season = "SUMMER"
    else: season = "FALL"
    
    year = now.year if month != 12 or season != "WINTER" else now.year + 1
    
    try:
        from anilist import fetch_seasonal_intel
        res = await fetch_seasonal_intel(year, season, 1)
        count = len(res.get("data", []))
        print(f"[WORKER] Seasonal cache warmed for {season} {year} ({count} titles)")
    except Exception as e:
        print(f"[WORKER] Failed to warm seasonal cache: {e}")

async def compute_user_genre_weights(ctx, username: str):
    """
    ARQ Background Task: Computes and stores the user's genre weight vector.
    Eliminates the O(n) linear scan on the Discover page read path (S-1 fix).
    Triggered on every collection mutation with _job_id deduplication to absorb
    write amplification during batch imports.
    """
    job_id = ctx.get('job_id')
    job_try = ctx.get('job_try')
    print(f"[Job {job_id}] Computing genre weights for {username}. Attempt {job_try}")

    import database as db
    from utils.cache_manager import cache

    try:
        # 1. Fetch the user's full collection
        items = db.get_user_anime(username, "All")

        weights = {}

        # 2. Run the deterministic weight formula
        if items:
            status_weights = {"Completed": 3, "Watching": 2, "Plan to Watch": 1, "Dropped": -1}

            for item in items:
                base_w = status_weights.get(item.status, 1)
                if item.status == "Dropped" and item.drop_reason:
                    base_w = -3

                multiplier = (item.score / 5.0) if item.score and item.score > 0 else 1.0
                final_w = base_w * multiplier

                if item.genres:
                    for g in [x.strip() for x in item.genres.split(',') if x.strip()]:
                        weights[g] = weights.get(g, 0) + final_w

        # 3. Persist to Postgres as source of truth
        with db.get_db() as session:
            session.query(db.User).filter(
                db.User.username == username
            ).update({"genre_weights": weights})
            session.commit()

        # 4. Write to Redis hot cache (86400s = 24 hours)
        await cache.set(f"user:{username}:genre_weights", weights, ttl=86400)

        print(f"[Job {job_id}] Completed weight computation for {username}. Indexed {len(weights)} genres.")
        return {"status": "success", "username": username, "genres_indexed": len(weights)}

    except Exception as e:
        sentry_sdk.capture_exception(e)
        print(f"[Job {job_id}] Error computing weights for {username}: {e}")
        return {"status": "error", "message": str(e)}


class WorkerSettings:
    """
    ARQ Worker configuration.
    To run: `arq core.worker.WorkerSettings`
    """
    functions = [sync_external_library, dispatch_notification, fetch_missing_metadata, compute_user_genre_weights]

    cron_jobs = [
        # Run every 5 minutes (covers the 15-min airing window while reducing DB/Redis wakeups)
        cron(check_upcoming_episodes, minute=set(range(0, 60, 5))),
        cron(refresh_seasonal_cache, hour=set([0, 6, 12, 18]), minute=0)
    ]
    redis_settings = RedisSettings.from_dsn(os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"))
    on_startup = startup
    on_shutdown = shutdown
    max_jobs = 10
    # Reduce idle Redis polling frequency for free-tier Redis/compute efficiency
    poll_delay = float(os.getenv("ARQ_POLL_DELAY", 15))
    # 500 titles * 2s sleep = 1000s. Default 60s would kill large imports prematurely.
    job_timeout = 3600
