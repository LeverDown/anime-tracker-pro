import os
import asyncio
import inspect
import json
import logging
import sentry_sdk
from datetime import datetime
from typing import Optional
import httpx
import requests
from arq import Retry, func
from arq.connections import RedisSettings
from redis.exceptions import RedisError
from sqlalchemy import func as sa_func
from sqlalchemy.exc import DisconnectionError, InterfaceError, OperationalError, TimeoutError as SATimeoutError
from utils.schedule_utils import UpstreamProviderError
from core.settings import load_env_files, validate_settings
from core.logging import (
    bind_job_id,
    configure_logging,
    redact_identifier,
    reset_job_id,
)

load_env_files()
_worker_settings = validate_settings()
configure_logging()

logger = logging.getLogger(__name__)

# Initialize Sentry for worker process aligned with backend PII/sampling policy
if _worker_settings.sentry_dsn:
    sentry_sdk.init(
        dsn=_worker_settings.sentry_dsn,
        send_default_pii=False,
        traces_sample_rate=_worker_settings.sentry_traces_sample_rate,
        profiles_sample_rate=_worker_settings.sentry_profiles_sample_rate,
    )

DIRTY_FLAG_TTL_SECONDS = 3600
MAX_DIRTY_PASSES = 5
RETRY_BACKOFF_BASE_SECONDS = 5
RETRY_BACKOFF_MAX_SECONDS = 60

TRANSIENT_EXCEPTIONS = (
    OSError,
    TimeoutError,
    asyncio.TimeoutError,
    ConnectionError,
    RedisError,
    OperationalError,
    InterfaceError,
    DisconnectionError,
    SATimeoutError,
    httpx.HTTPError,
    requests.RequestException,
    UpstreamProviderError,
)


def dirty_flag_key(job_id_prefix: str, username: str) -> str:
    return f"dirty:{job_id_prefix}:{username.strip().lower()}"


def compute_retry_backoff(job_try: Optional[int]) -> int:
    attempt = max(1, int(job_try or 1))
    return min(RETRY_BACKOFF_MAX_SECONDS, RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))


def is_transient_error(exc: Exception) -> bool:
    return isinstance(exc, TRANSIENT_EXCEPTIONS)


async def _maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


async def _clear_dirty_flag(redis_client, key: str) -> None:
    if redis_client is None or not hasattr(redis_client, "delete"):
        return
    try:
        await _maybe_await(redis_client.delete(key))
    except Exception as exc:
        logger.warning("[WORKER] Failed to clear dirty flag %s: %s", key, exc)


async def _is_dirty_flag_set(redis_client, key: str) -> bool:
    if redis_client is None or not hasattr(redis_client, "get"):
        return False
    try:
        val = await _maybe_await(redis_client.get(key))
    except Exception as exc:
        logger.warning("[WORKER] Failed to check dirty flag %s: %s", key, exc)
        return False
    return isinstance(val, (bytes, bytearray, str, int)) and bool(val) and val not in (b"0", "0", 0)


async def enqueue_debounced_job(
    arq_pool,
    function_name: str,
    username: str,
    *,
    job_id_prefix: str,
    defer_by: int = 0,
):
    """Set a per-user dirty flag and enqueue a deduplicated job without failing committed writes."""
    canonical_key = username.strip().lower()
    redacted_user = redact_identifier(canonical_key)
    if arq_pool is None or not hasattr(arq_pool, "enqueue_job"):
        logger.warning("ARQ pool unavailable; skipped enqueue for %s (%s)", function_name, redacted_user)
        return None

    dirty_key = dirty_flag_key(job_id_prefix, canonical_key)
    job_id = f"{job_id_prefix}:{canonical_key}"

    try:
        if hasattr(arq_pool, "set"):
            await _maybe_await(arq_pool.set(dirty_key, "1", ex=DIRTY_FLAG_TTL_SECONDS))
        return await arq_pool.enqueue_job(
            function_name,
            username,
            _job_id=job_id,
            _defer_by=defer_by,
        )
    except Exception as exc:
        logger.exception("Failed to enqueue %s (%s): %s", function_name, redacted_user, exc)
        sentry_sdk.capture_exception(exc)
        return None

async def sync_external_library(ctx, username: str, provider: str):
    """
    Background task to sync with external providers (AniList/MAL).
    Offloads high-latency API calls from the main event loop.
    """
    job_id = ctx.get("job_id") if isinstance(ctx, dict) else "sync_external_library"
    job_token = bind_job_id(str(job_id or "sync_external_library"))
    redacted_user = redact_identifier(username)
    logger.info("Starting external sync (%s, provider=%s)", redacted_user, provider)
    try:
        # Implementation of external sync logic
        await asyncio.sleep(2)
        logger.info("Completed external sync (%s, provider=%s)", redacted_user, provider)
        return {"status": "success", "username": username}
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.exception("External sync failed (%s): %s", redacted_user, e)
        return {"status": "error", "message": str(e)}
    finally:
        reset_job_id(job_token)

async def dispatch_notification(ctx, username: str, message: str, anime_id: int):
    """
    Background task for notification distribution.
    DEPRECATED: Notifications were removed during community social module teardown.
    """
    job_id = ctx.get("job_id") if isinstance(ctx, dict) else "dispatch_notification"
    job_token = bind_job_id(str(job_id or "dispatch_notification"))
    try:
        logger.info("Notification distribution skipped (disabled, recipient=%s anime_id=%s)", redact_identifier(username), anime_id)
        return True
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return False
    finally:
        reset_job_id(job_token)

async def fetch_missing_metadata(ctx, username: str):
    job_id = ctx.get('job_id') if isinstance(ctx, dict) else None
    job_try = ctx.get('job_try', 1) if isinstance(ctx, dict) else 1
    redis_client = ctx.get('redis') if isinstance(ctx, dict) else None
    dirty_key = dirty_flag_key("sync_meta", username)
    redacted_user = redact_identifier(username)
    job_token = bind_job_id(str(job_id or f"sync_meta:{redacted_user}"))
    logger.info("Starting metadata fetch (%s, attempt=%s)", redacted_user, job_try)

    from database import get_db
    from sqlalchemy import text
    from anilist import fetch_anilist_media
    from utils.rate_limiter import anilist_limiter
    from utils.fallback_logger import log_fallback_event

    select_missing_query = text("""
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

    def _load_missing_items() -> list[tuple]:
        with get_db() as session:
            return session.execute(select_missing_query, {'user_id': username}).fetchall()

    def _persist_item_update(params: dict, chain_ids: Optional[list], resolved_series: Optional[str]) -> None:
        with get_db() as session:
            if resolved_series and chain_ids:
                from core.series_grouper import backpropagate_series_name
                with session.begin_nested():
                    backpropagate_series_name(session, chain_ids, resolved_series)
            with session.begin_nested():
                session.execute(update_query, params)
            session.commit()

    try:
        total_processed = 0
        passes = 0

        async with httpx.AsyncClient(timeout=10.0) as jikan_client:
            while True:
                passes += 1
                await _clear_dirty_flag(redis_client, dirty_key)

                # Short read-only DB transaction; connection released before any external HTTP I/O
                missing_items = await asyncio.to_thread(_load_missing_items)

                if not missing_items:
                    logger.info("No missing metadata (%s)", redacted_user)
                else:
                    total_missing = len(missing_items)
                    processed_count = 0
                    logger.info("Found %s items missing metadata (%s)", total_missing, redacted_user)

                    for row in missing_items:
                        anilist_id, mal_id, title_romaji, anime_uuid = row
                        img_url = None
                        genres_json = None
                        fetched_anilist_id = None
                        episodes = None
                        season_year = None
                        media_format = None
                        resolved_series_name = None
                        chain_ids_to_propagate = None
                        title_english = None
                        title_native = None
                        title_sort = None
                        last_sync = None

                        try:
                            # 1. AniList Lookup (outside any DB session; fall back to Jikan on outage)
                            await anilist_limiter.acquire()
                            try:
                                best_match = await fetch_anilist_media(mal_id if mal_id else anilist_id, is_mal=bool(mal_id))
                            except UpstreamProviderError:
                                best_match = None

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

                                effective_mal_id = mal_id or best_match.get('idMal')
                                if effective_mal_id:
                                    try:
                                        from core.series_grouper import resolve_series_chain
                                        seed_title = title_english or best_match.get('title_romaji') or title_romaji or ''
                                        resolved_series_name, chain_ids_to_propagate = await resolve_series_chain(
                                            effective_mal_id,
                                            seed_title=seed_title,
                                            seed_format=media_format,
                                            seed_year=season_year,
                                        )
                                    except Exception as sg_err:
                                        logger.warning("series_grouper failed (anime_uuid=%s): %s", anime_uuid, sg_err)

                                last_sync = datetime.utcnow()
                            else:
                                # 2. Async Jikan Fallback if AniList fails (outside any DB session)
                                try:
                                    if mal_id:
                                        log_fallback_event("fetch_missing_metadata", "no_anilist_match", mal_id=mal_id)
                                        r = await jikan_client.get(f"https://api.jikan.moe/v4/anime/{mal_id}")
                                        if r.status_code == 200:
                                            j_data = r.json().get('data', {})
                                            img_url = j_data.get('images', {}).get('jpg', {}).get('large_image_url')
                                            genres_json = json.dumps([{"name": g.get("name")} for g in j_data.get('genres', [])])
                                        elif r.status_code == 404:
                                            pass
                                        else:
                                            continue
                                except Exception as je:
                                    logger.warning("Jikan fallback failed (mal_id=%s): %s", mal_id, je)
                                    continue

                            if not img_url:
                                last_sync = datetime.utcnow()

                            # Short isolated DB write transaction
                            await asyncio.to_thread(
                                _persist_item_update,
                                {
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
                                },
                                chain_ids_to_propagate,
                                resolved_series_name,
                            )
                            processed_count += 1

                        except Exception as item_error:
                            logger.warning("Error processing metadata item (anime_uuid=%s): %s", anime_uuid, item_error)

                    total_processed += processed_count
                    logger.info("Metadata pass %s done (%s, processed=%s/%s)", passes, redacted_user, processed_count, total_missing)

                if not await _is_dirty_flag_set(redis_client, dirty_key):
                    break
                if passes >= MAX_DIRTY_PASSES:
                    logger.info("Dirty flag still set after %s passes (%s); deferring retry", passes, redacted_user)
                    raise Retry(defer=RETRY_BACKOFF_BASE_SECONDS)

        return {"status": "success", "processed": total_processed}

    except Retry:
        raise
    except Exception as e:
        sentry_sdk.capture_exception(e)
        if is_transient_error(e):
            defer_s = compute_retry_backoff(job_try)
            logger.warning("Transient error fetching metadata (%s attempt=%s): %s; retrying in %ss", redacted_user, job_try, e, defer_s)
            raise Retry(defer=defer_s) from e
        logger.exception("Error fetching metadata (%s): %s", redacted_user, e)
        raise
    finally:
        reset_job_id(job_token)

async def startup(ctx):
    from database import get_db
    from sqlalchemy import text

    def _ping_db():
        with get_db() as session:
            session.execute(text("SELECT 1"))

    await asyncio.to_thread(_ping_db)
    redis_client = ctx.get("redis") if isinstance(ctx, dict) else None
    if redis_client is not None:
        await redis_client.ping()
    logger.info("Worker Distribution Engine initialized (DB & Redis verified)")

async def shutdown(ctx):
    logger.info("Worker Distribution Engine shutting down")

import json
from datetime import datetime
from zoneinfo import ZoneInfo
from arq.cron import cron

ALERT_ELIGIBLE_STATUSES = ("Watching", "Plan to Watch")
ALERT_WINDOW_SECONDS = 900


async def check_upcoming_episodes(ctx):
    job_id = (ctx.get("job_id") if isinstance(ctx, dict) else None) or "cron:check_upcoming_episodes"
    job_token = bind_job_id(str(job_id))
    try:
        logger.info("Checking for upcoming airing episodes")
        from database import get_db, UserAnimeList, Anime
        from anilist import fetch_airing_schedule, fetch_from_anilist
        from utils.schedule_utils import AniListFetchError, normalize_to_uif

        redis_client = ctx['redis']

        # 1. Query airing episodes for the exact [now, now + 900s] UTC window (handles midnight boundaries)
        now_utc = datetime.now(ZoneInfo("UTC"))
        now_unix = int(now_utc.timestamp())
        window_end_unix = now_unix + ALERT_WINDOW_SECONDS
        window_end_utc = datetime.fromtimestamp(window_end_unix, ZoneInfo("UTC"))

        try:
            raw_schedules = await fetch_from_anilist(now_unix - 1, window_end_unix + 1)
            schedule = normalize_to_uif("anilist", raw_schedules)
        except AniListFetchError as e:
            logger.warning("AniList window fetch failed (%s); falling back to day schedule", e)
            days_to_check = [now_utc.strftime("%A").lower()]
            end_day = window_end_utc.strftime("%A").lower()
            if end_day not in days_to_check:
                days_to_check.append(end_day)
            schedule = []
            for day_name in days_to_check:
                try:
                    schedule.extend(await fetch_airing_schedule(day_name, "UTC"))
                except Exception as fallback_err:
                    logger.warning("Fallback schedule fetch failed for %s: %s", day_name, fallback_err)
            if not schedule:
                return
        except Exception as e:
            logger.error("Failed to fetch global airing schedule: %s", e)
            return

        # 2. Filter Airing Episodes (Next 15 minutes) with at least one non-null ID
        airing_episodes = []
        anilist_ids = set()
        mal_ids = set()

        for ep in schedule:
            airing_at = ep.get('airing_at')
            if not isinstance(airing_at, (int, float)):
                continue
            if 0 <= airing_at - now_unix <= ALERT_WINDOW_SECONDS:
                ep_anilist_id = ep.get('id')
                ep_mal_id = ep.get('id_mal')
                if ep_anilist_id is None and ep_mal_id is None:
                    continue
                airing_episodes.append(ep)
                if ep_anilist_id is not None:
                    anilist_ids.add(ep_anilist_id)
                if ep_mal_id is not None:
                    mal_ids.add(ep_mal_id)

        # 3. Short-circuit if no episodes airing
        if not airing_episodes:
            return

        # 4. Single Bulk SQL Query filtered to active watching/planning entries and non-null IDs
        with get_db() as session:
            query_anilist = (
                session.query(UserAnimeList.user_id, Anime.anilist_id, Anime.mal_id)
                .join(Anime, UserAnimeList.anime_id == Anime.id)
                .filter(
                    Anime.anilist_id.isnot(None),
                    Anime.anilist_id.in_(anilist_ids),
                    UserAnimeList.status.in_(ALERT_ELIGIBLE_STATUSES),
                )
                if anilist_ids
                else None
            )

            query_mal = (
                session.query(UserAnimeList.user_id, Anime.anilist_id, Anime.mal_id)
                .join(Anime, UserAnimeList.anime_id == Anime.id)
                .filter(
                    Anime.mal_id.isnot(None),
                    Anime.mal_id.in_(mal_ids),
                    UserAnimeList.status.in_(ALERT_ELIGIBLE_STATUSES),
                )
                if mal_ids
                else None
            )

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

        # 5. Match only non-null IDs of the same ID space & prepare dedup claims
        dedup_pipeline = redis_client.pipeline()
        alerts_to_check = []
        seen_dedup_keys = set()

        for user_id, a_id, m_id in tracking_users:
            for ep in airing_episodes:
                ep_anilist_id = ep.get('id')
                ep_mal_id = ep.get('id_mal')
                anilist_match = ep_anilist_id is not None and a_id is not None and ep_anilist_id == a_id
                mal_match = ep_mal_id is not None and m_id is not None and ep_mal_id == m_id
                if not (anilist_match or mal_match):
                    continue

                ep_id_part = ep_anilist_id if ep_anilist_id is not None else f"mal_{ep_mal_id}"
                ep_num = ep.get('episode') or 0
                dedup_key = f"alert_sent:{user_id}:{ep_id_part}:{ep_num}"
                if dedup_key in seen_dedup_keys:
                    continue
                seen_dedup_keys.add(dedup_key)
                alerts_to_check.append({
                    "user_id": user_id,
                    "ep": ep,
                    "ep_id_part": ep_id_part,
                    "ep_num": ep_num,
                    "dedup_key": dedup_key,
                })
                dedup_pipeline.set(dedup_key, "1", nx=True, ex=3600)

        if not alerts_to_check:
            return

        # Execute all SETNX claims in one round-trip
        dedup_results = await dedup_pipeline.execute()

        # 6. Publish SSE Events Pipeline; release claimed dedup keys if publish fails
        publish_pipeline = redis_client.pipeline()
        claimed_keys = []

        for alert, was_set in zip(alerts_to_check, dedup_results):
            if was_set:
                ep = alert["ep"]
                user_id = alert["user_id"]
                claimed_keys.append(alert["dedup_key"])
                logger.info(
                    "Publishing airing alert (%s media_id=%s ep=%s)",
                    redact_identifier(user_id),
                    ep.get('id') if ep.get('id') is not None else ep.get('id_mal'),
                    alert['ep_num'],
                )
                channel = f"sse:alerts:{user_id}"
                event_data = {
                    "anime_id": ep.get('id') if ep.get('id') is not None else ep.get('id_mal'),
                    "title": ep.get('title_romaji') or ep.get('title'),
                    "episode": alert['ep_num'],
                    "airing_at": ep.get('airing_at'),
                    "cover_image": ep.get('cover_image'),
                }
                publish_pipeline.publish(channel, json.dumps({"event": "airing_alert", "data": event_data}))

        if claimed_keys:
            try:
                await publish_pipeline.execute()
            except Exception:
                if hasattr(redis_client, "delete"):
                    try:
                        await _maybe_await(redis_client.delete(*claimed_keys))
                    except Exception as del_err:
                        logger.warning("Failed to release dedup keys after publish error: %s", del_err)
                raise
    finally:
        reset_job_id(job_token)

def get_current_anilist_season(now: Optional[datetime] = None) -> tuple[int, str]:
    """Return AniList (year, season): Jan-Mar WINTER, Apr-Jun SPRING, Jul-Sep SUMMER, Oct-Dec FALL."""
    current = now or datetime.now(ZoneInfo("UTC"))
    month = current.month
    if month <= 3:
        season = "WINTER"
    elif month <= 6:
        season = "SPRING"
    elif month <= 9:
        season = "SUMMER"
    else:
        season = "FALL"
    return current.year, season


async def refresh_seasonal_cache(ctx):
    """Pure cache-warmer — fetches seasonal data to prime the cache.
    No longer publishes SSE events (Seasonal Intel modal removed).
    """
    job_id = (ctx.get("job_id") if isinstance(ctx, dict) else None) or "cron:refresh_seasonal_cache"
    job_token = bind_job_id(str(job_id))
    logger.info("Warming seasonal cache")
    year, season = get_current_anilist_season()
    
    try:
        from anilist import fetch_seasonal_intel
        res = await fetch_seasonal_intel(year, season, 1)
        count = len(res.get("data", []))
        logger.info("Seasonal cache warmed (season=%s year=%s titles=%s)", season, year, count)
    except Exception as e:
        logger.warning("Failed to warm seasonal cache: %s", e)
    finally:
        reset_job_id(job_token)

async def compute_user_genre_weights(ctx, username: str):
    """
    ARQ Background Task: Computes and stores the user's genre weight vector.
    Eliminates the O(n) linear scan on the Discover page read path (S-1 fix).
    Triggered on every collection mutation with _job_id deduplication and a
    per-user dirty flag to absorb concurrent writes during execution.
    """
    job_id = ctx.get('job_id') if isinstance(ctx, dict) else None
    job_try = ctx.get('job_try', 1) if isinstance(ctx, dict) else 1
    redis_client = ctx.get('redis') if isinstance(ctx, dict) else None
    dirty_key = dirty_flag_key("compute_weights", username)
    redacted_user = redact_identifier(username)
    job_token = bind_job_id(str(job_id or f"compute_weights:{redacted_user}"))
    logger.info("Computing genre weights (%s attempt=%s)", redacted_user, job_try)

    import database as db
    from utils.cache_manager import cache

    status_weights = {"Completed": 3, "Watching": 2, "Plan to Watch": 1, "Dropped": -1}
    passes = 0
    weights = {}

    try:
        while True:
            passes += 1
            await _clear_dirty_flag(redis_client, dirty_key)

            # 1. Fetch the user's full collection
            items = db.get_user_anime(username, "All")

            weights = {}

            # 2. Run the deterministic weight formula
            if items:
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
                    sa_func.lower(db.User.username) == sa_func.lower(username)
                ).update({"genre_weights": weights}, synchronize_session=False)
                session.commit()

            # 4. Write to Redis hot cache (86400s = 24 hours)
            await cache.set(f"user:{username}:genre_weights", weights, ttl=86400)

            if not await _is_dirty_flag_set(redis_client, dirty_key):
                break
            if passes >= MAX_DIRTY_PASSES:
                logger.info("Dirty flag still set after %s passes (%s); deferring retry", passes, redacted_user)
                raise Retry(defer=RETRY_BACKOFF_BASE_SECONDS)

        logger.info("Completed weight computation (%s genres_indexed=%s)", redacted_user, len(weights))
        return {"status": "success", "username": username, "genres_indexed": len(weights)}

    except Retry:
        raise
    except Exception as e:
        sentry_sdk.capture_exception(e)
        if is_transient_error(e):
            defer_s = compute_retry_backoff(job_try)
            logger.warning("Transient error computing weights (%s attempt=%s): %s; retrying in %ss", redacted_user, job_try, e, defer_s)
            raise Retry(defer=defer_s) from e
        logger.exception("Error computing weights (%s): %s", redacted_user, e)
        raise
    finally:
        reset_job_id(job_token)


ANILIST_SYNC_CHUNK_SIZE = 100
SYNC_JOB_TTL_SECONDS = 3600


async def _write_sync_job_state(job_id: str, state: dict) -> None:
    from utils.cache_manager import cache
    await cache.set(f"sync_job:{job_id}", state, ttl=SYNC_JOB_TTL_SECONDS)


async def sync_anilist_collection(ctx, job_id: str, username: str, anilist_username: str):
    """Queued ARQ worker job: fetch an AniList list, chunk it, and merge via batch_import_anime."""
    from anilist import fetch_anilist_user_list
    import database as db

    redacted_user = redact_identifier(username)
    job_token = bind_job_id(str(job_id or f"sync_anilist:{redacted_user}"))
    state = {
        "job_id": job_id,
        "username": username,
        "anilist_username": anilist_username,
        "status": "queued",
        "total": 0,
        "processed": 0,
        "inserted": 0,
        "updated": 0,
        "failed": 0,
        "error": None,
    }
    try:
        logger.info("Starting AniList collection sync (%s)", redacted_user)
        await _write_sync_job_state(job_id, state)
        data_list = await fetch_anilist_user_list(anilist_username)
        if data_list is None:
            state["status"] = "failed"
            state["error"] = f"Unable to fetch AniList collection for '{anilist_username}'."
            await _write_sync_job_state(job_id, state)
            return state

        total = len(data_list)
        state["total"] = total
        await _write_sync_job_state(job_id, state)

        for start in range(0, total, ANILIST_SYNC_CHUNK_SIZE):
            chunk = data_list[start : start + ANILIST_SYNC_CHUNK_SIZE]
            chunk_stats = db.batch_import_anime(username, chunk)
            state["processed"] += len(chunk)
            state["inserted"] += chunk_stats.get("inserted", 0)
            state["updated"] += chunk_stats.get("updated", 0)
            state["failed"] += chunk_stats.get("failed", 0)
            await _write_sync_job_state(job_id, state)

        # Follow-up enrichment & recommendation weights (best effort)
        redis_pool = ctx.get("redis") if isinstance(ctx, dict) else None
        await enqueue_debounced_job(
            redis_pool,
            "fetch_missing_metadata",
            username,
            job_id_prefix="sync_meta",
        )
        await enqueue_debounced_job(
            redis_pool,
            "compute_user_genre_weights",
            username,
            job_id_prefix="compute_weights",
        )

        state["status"] = "succeeded"
        logger.info(
            "Completed AniList collection sync (%s total=%s inserted=%s updated=%s failed=%s)",
            redacted_user,
            total,
            state["inserted"],
            state["updated"],
            state["failed"],
        )
        await _write_sync_job_state(job_id, state)
        return state
    except Exception as e:
        logger.exception("AniList sync failed (%s): %s", redacted_user, e)
        sentry_sdk.capture_exception(e)
        state["status"] = "failed"
        state["error"] = "AniList sync failed due to an internal error."
        await _write_sync_job_state(job_id, state)
        return state
    finally:
        reset_job_id(job_token)


class WorkerSettings:
    """
    ARQ Worker configuration.
    To run: `arq core.worker.WorkerSettings`
    """
    functions = [
        sync_external_library,
        func(sync_anilist_collection, keep_result=0),
        dispatch_notification,
        func(fetch_missing_metadata, keep_result=0),
        func(compute_user_genre_weights, keep_result=0),
    ]

    cron_jobs = [
        # Run every 5 minutes (covers the 15-min airing window while reducing DB/Redis wakeups)
        cron(check_upcoming_episodes, minute=set(range(0, 60, 5))),
        cron(refresh_seasonal_cache, hour=set([0, 6, 12, 18]), minute=0)
    ]
    from core.settings import get_settings as _get_worker_settings
    redis_settings = RedisSettings.from_dsn(_get_worker_settings().redis_url)
    on_startup = startup
    on_shutdown = shutdown
    health_check_interval = 30
    max_jobs = 10
    max_tries = 5
    # Reduce idle Redis polling frequency for free-tier Redis/compute efficiency
    poll_delay = float(os.getenv("ARQ_POLL_DELAY", 15))
    # 500 titles * 2s sleep = 1000s. Default 60s would kill large imports prematurely.
    job_timeout = 3600
