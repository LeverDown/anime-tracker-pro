import asyncio
import uuid
from datetime import datetime, timedelta
import httpx
import sentry_sdk
from sqlalchemy.orm import Session
from fastapi import HTTPException
import json
import logging
from typing import Optional, Dict, Any

from database import ProviderCache, Anime, get_db
from anilist import fetch_anilist_media
from utils.fallback_logger import log_fallback_event  # Phase 1
from utils.cache_manager import cache
from utils.schedule_utils import UpstreamProviderError

STALE_PROVIDER_CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 days stale backup

logger = logging.getLogger(__name__)


def _lookup_local_anime_ids(media_id: int) -> Optional[tuple[Optional[int], Optional[int], Optional[str]]]:
    """Short-lived DB lookup for (anilist_id, mal_id, title_romaji) without holding a connection during HTTP."""
    with get_db() as session:
        rec = session.query(Anime.anilist_id, Anime.mal_id, Anime.title_romaji).filter(
            (Anime.anilist_id == media_id) | (Anime.mal_id == media_id)
        ).first()
        if not rec:
            return None
        return rec[0], rec[1], rec[2]


class MetadataEngine:
    def __init__(self, db_session: Optional[Session] = None):
        self.db = db_session

    async def get_cached_provider_data(self, provider: str, external_id: str) -> Optional[Dict[str, Any]]:
        """Fetch provider metadata from Redis cache."""
        redis_key = f"provider_cache:{provider}:{external_id}"
        return await cache.get(redis_key)

    async def get_stale_provider_data(self, provider: str, external_id: str) -> Optional[Dict[str, Any]]:
        """Fetch stale fallback metadata when upstream providers are experiencing an outage."""
        stale_key = f"stale:provider_cache:{provider}:{external_id}"
        return await cache.get(stale_key)

    async def set_cached_provider_data(self, provider: str, external_id: str, payload: dict, ttl_seconds: int = 3600):
        """Store provider metadata in Redis cache (and stale backup) only for valid data."""
        if not payload or not isinstance(payload, dict) or not payload.get("data"):
            return
        redis_key = f"provider_cache:{provider}:{external_id}"
        stale_key = f"stale:provider_cache:{provider}:{external_id}"
        await cache.set(redis_key, payload, ttl=ttl_seconds)
        await cache.set(stale_key, payload, ttl=max(ttl_seconds, STALE_PROVIDER_CACHE_TTL_SECONDS))

    async def fetch_jikan_media(self, media_id: int):
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(f"https://api.jikan.moe/v4/anime/{media_id}/full")
            if r.status_code == 404:
                return None
            if r.status_code == 429 or r.status_code >= 500:
                raise UpstreamProviderError(
                    f"Jikan returned HTTP {r.status_code} for media {media_id}",
                    provider="jikan",
                    status_code=503,
                )
            r.raise_for_status()

            data = r.json().get('data')
            if data:
                data['external_links'] = [{"site": ex['name'], "url": ex['url'], "type": "Official"} for ex in data.get('external', [])]
                return {"data": data, "source": "jikan"}
            return None
        except UpstreamProviderError:
            raise
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise UpstreamProviderError(
                f"Jikan HTTP error {e.response.status_code} for media {media_id}",
                provider="jikan",
                status_code=503,
            ) from e
        except httpx.HTTPError as e:
            raise UpstreamProviderError(
                f"Jikan request failed for media {media_id}: {type(e).__name__}",
                provider="jikan",
                status_code=503,
            ) from e

    async def resolve_anime_details(self, media_id: int):
        logger.debug("Resolving metadata for media_id=%s", media_id)
        # Check fresh AniList / Jikan cache
        anilist_cache = await self.get_cached_provider_data("anilist", str(media_id))
        if anilist_cache:
            logger.debug("Metadata cache hit (provider=anilist media_id=%s)", media_id)
            return anilist_cache

        jikan_cache = await self.get_cached_provider_data("jikan", str(media_id))
        if jikan_cache:
            logger.debug("Metadata cache hit (provider=jikan media_id=%s)", media_id)
            return jikan_cache

        anilist_failed = False
        jikan_failed = False

        # Provider 1: AniList
        try:
            # 1. Check local canonical records in a short threadpooled DB read (closed before any HTTP I/O)
            if self.db is not None:
                rec = self.db.query(Anime.anilist_id, Anime.mal_id, Anime.title_romaji).filter(
                    (Anime.anilist_id == media_id) | (Anime.mal_id == media_id)
                ).first()
                local_ids = (rec[0], rec[1], rec[2]) if rec else None
            else:
                local_ids = await asyncio.to_thread(_lookup_local_anime_ids, media_id)

            al_data = None
            if local_ids:
                local_al, local_mal, _local_title = local_ids
                logger.debug("Local catalog IDs matched (media_id=%s al=%s mal=%s)", media_id, local_al, local_mal)
                if local_al == media_id:
                    al_data = await fetch_anilist_media(media_id, is_mal=False)
                else:
                    al_data = await fetch_anilist_media(media_id, is_mal=True)
            else:
                logger.debug("No local catalog match for media_id=%s; querying AniList (MAL then AniList)", media_id)
                al_data = await fetch_anilist_media(media_id, is_mal=True)
                if not al_data:
                    al_data = await fetch_anilist_media(media_id, is_mal=False)

            if al_data:
                result = {"data": al_data, "source": "anilist"}
                await self.set_cached_provider_data("anilist", str(media_id), result, ttl_seconds=3600)
                return result

        except Exception as e:
            anilist_failed = True
            # Phase 1: log AniList->Jikan fallback event
            log_fallback_event(
                "resolve_anime_details",
                str(getattr(getattr(e, 'response', None), 'status_code', None) or type(e).__name__),
            )
            sentry_sdk.capture_message(
                f"Provider Failure: AniList failed for anime {media_id}. Error: {e}",
                level="warning"
            )

        # Provider 2: Jikan (Fallback)
        try:
            j_data = await self.fetch_jikan_media(media_id)
            if j_data:
                # Phase 4: 30min TTL for Jikan cover/metadata fallback (stable data)
                await self.set_cached_provider_data("jikan", str(media_id), j_data, ttl_seconds=1800)
                return j_data
        except HTTPException as he:
            if he.status_code == 404:
                if not anilist_failed:
                    raise he
            else:
                jikan_failed = True
        except Exception as e:
            jikan_failed = True
            sentry_sdk.capture_message(
                f"Provider Failure: Jikan failed for anime {media_id}. Error: {e}",
                level="warning"
            )

        # Only return 404 when providers succeeded and confirmed the ID is absent.
        if not anilist_failed and not jikan_failed:
            raise HTTPException(status_code=404, detail="Anime not found in AniList or Jikan.")

        # On upstream failure, serve stale cached metadata if available.
        for provider_name in ("anilist", "jikan"):
            stale = await self.get_stale_provider_data(provider_name, str(media_id))
            if stale:
                logger.warning("Serving stale %s provider cache for media %s during outage", provider_name, media_id)
                return stale

        raise UpstreamProviderError(
            f"Unable to fetch details for anime {media_id}: upstream providers are unavailable.",
            provider="anilist+jikan",
            status_code=503,
        )
