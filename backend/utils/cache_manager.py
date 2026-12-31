import json
import logging
import os
from typing import Any, Optional
from urllib.parse import urlparse
import redis
import redis.asyncio as aioredis
from core.settings import get_settings

logger = logging.getLogger(__name__)


class CacheUnavailableError(RuntimeError):
    """Raised when Redis cannot be reached for a fail-closed security operation."""
    pass


class CacheManager:
    def __init__(self, host=None, port=None, db=0, default_ttl=3600):
        self.default_ttl = default_ttl
        self.use_redis = True # Kept for backwards compatibility if referenced elsewhere
        
        # Resolve Redis URL strictly from validated application settings (never silent localhost)
        redis_url = get_settings().redis_url

        try:
            url = urlparse(redis_url)
            host = url.hostname or 'localhost'
            port = url.port or 6379
        except Exception:
            host = host or 'localhost'
            port = port or 6379

        try:
            # Sync client for synchronous routes running in threadpool
            self.redis_sync_client = redis.from_url(
                redis_url,
                socket_connect_timeout=5,
                socket_timeout=5,
                decode_responses=True
            )
            self.redis_sync_client.ping()

            # Async client for FastAPI async routes
            self.redis_client = aioredis.from_url(
                redis_url,
                socket_connect_timeout=5,
                socket_timeout=5,
                decode_responses=True
            )
            logger.info(f"✅ Redis Cache (Sync & Async) initialized successfully at {host}:{port}")
        except Exception as e:
            logger.critical(f"❌ CRITICAL: Failed to connect to Redis at {host}:{port}. Redis is required for cache manager.")
            raise RuntimeError(f"Redis connection failed: {e}") from e

    # ── Primary Async Interface ───────────────────────────────────────────────

    async def get(self, key: str) -> Optional[Any]:
        try:
            data = await self.redis_client.get(key)
            return json.loads(data) if data else None
        except Exception as e:
            logger.error(f"Redis Async GET Error: {e}")
            return None

    async def set(self, key: str, value: Any, ttl: Optional[int] = None):
        ttl = ttl if ttl is not None else self.default_ttl
        try:
            await self.redis_client.setex(key, ttl, json.dumps(value))
        except Exception as e:
            logger.error(f"Redis Async SET Error: {e}")

    async def delete(self, key: str):
        try:
            await self.redis_client.delete(key)
        except Exception as e:
            logger.error(f"Redis Async DELETE Error: {e}")

    # ── Sync Shim for Threadpool Calls ────────────────────────────────────────

    def get_sync(self, key: str, *, raise_on_error: bool = False) -> Optional[Any]:
        try:
            data = self.redis_sync_client.get(key)
            return json.loads(data) if data else None
        except Exception as e:
            logger.error(f"Redis Sync GET Error: {e}")
            if raise_on_error:
                raise CacheUnavailableError(f"Redis unavailable during read: {e}") from e
            return None

    def set_sync(self, key: str, value: Any, ttl: Optional[int] = None, *, raise_on_error: bool = False) -> bool:
        ttl = ttl if ttl is not None else self.default_ttl
        try:
            self.redis_sync_client.setex(key, max(1, int(ttl)), json.dumps(value))
            return True
        except Exception as e:
            logger.error(f"Redis Sync SET Error: {e}")
            if raise_on_error:
                raise CacheUnavailableError(f"Redis unavailable during write: {e}") from e
            return False

    def set_if_absent_sync(self, key: str, value: Any, ttl: int, *, raise_on_error: bool = True) -> bool:
        """Atomically set key with NX+EX. Returns True if newly set, False if already present."""
        try:
            return bool(self.redis_sync_client.set(key, json.dumps(value), nx=True, ex=max(1, int(ttl))))
        except Exception as e:
            logger.error(f"Redis Sync SETNX Error: {e}")
            if raise_on_error:
                raise CacheUnavailableError(f"Redis unavailable during atomic claim: {e}") from e
            return False

    def delete_sync(self, key: str):
        try:
            self.redis_sync_client.delete(key)
        except Exception as e:
            logger.error(f"Redis Sync DELETE Error: {e}")

# Singleton instance
cache = CacheManager(default_ttl=3600)
