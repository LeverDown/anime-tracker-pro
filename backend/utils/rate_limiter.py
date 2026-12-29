"""
rate_limiter.py
───────────────
Phase 2: Token-bucket / sliding-window rate limiter for AniList API calls.

Design goals:
  - No blocking time.sleep() — callers wait the minimum necessary time.
  - Thread-safe for concurrent background workers via a threading.Lock.
  - Redis-backed if available (shares the same Redis the app already uses);
    falls back to an in-process deque-based sliding window otherwise.
  - Singleton ``anilist_limiter`` exported for module-level import.
  - Default: 85 requests per 60 seconds (under AniList's 90 req/min limit).

Usage::

    from utils.rate_limiter import anilist_limiter

    anilist_limiter.acquire()   # blocks for at most the remaining window time
    response = requests.post(...)
"""
import time
import logging
import asyncio
import uuid
from collections import deque
from typing import Optional

logger = logging.getLogger(__name__)

class RateLimiter:
    """
    Sliding-window rate limiter utilizing asyncio.

    Uses Redis INCR/EXPIRE when Redis is available so that multiple worker
    processes share a single counter. Falls back to an in-process asyncio.Lock
    + deque-based sliding window for single-process deployments.
    """

    def __init__(
        self,
        max_requests: int = 85,
        window_seconds: int = 60,
        redis_client=None,
        name: str = "anilist",
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.name = name
        self._lock = asyncio.Lock()
        self._timestamps: deque = deque()  # in-process fallback
        self._redis: Optional[object] = None
        self._local_hard_reset: float = 0.0

        if redis_client is not None:
            self._redis = redis_client
        else:
            try:
                from utils.cache_manager import cache
                if cache.use_redis and getattr(cache, 'redis_client', None):
                    self._redis = cache.redis_client
                    logger.info("RateLimiter '%s': using Async Redis backend.", self.name)
            except Exception:
                pass

        if not self._redis:
            logger.info("RateLimiter '%s': Redis unavailable, using in-process sliding window.", self.name)

    async def update_limits(self, headers: dict) -> None:
        """Secondary safety net: updates the global reset time if remaining == 0."""
        rem_str = headers.get('X-RateLimit-Remaining')
        res_str = headers.get('X-RateLimit-Reset')
        if rem_str is None or res_str is None:
            return
        
        try:
            remaining = int(rem_str)
            reset_time = int(res_str)
            if remaining == 0:
                now = int(time.time())
                ttl = max(1, reset_time - now + 10)
                if self._redis:
                    current_hard_reset = await self._redis.get(f"ratelimit:{self.name}:hard_reset")
                    if not current_hard_reset or float(current_hard_reset) < reset_time:
                        await self._redis.set(f"ratelimit:{self.name}:hard_reset", reset_time, ex=ttl)
                else:
                    async with self._lock:
                        if self._local_hard_reset < reset_time:
                            self._local_hard_reset = float(reset_time)
        except Exception as e:
            logger.warning("RateLimiter '%s': header parsing error: %s", self.name, e)

    async def acquire(self) -> None:
        """Acquire a rate-limit token, yielding the event loop if necessary."""
        if self._redis:
            await self._acquire_redis()
        else:
            await self._acquire_local()

    async def _check_hard_reset_redis(self) -> None:
        try:
            hard_reset_raw = await self._redis.get(f"ratelimit:{self.name}:hard_reset")
            if hard_reset_raw:
                hard_reset = float(hard_reset_raw)
                now = time.time()
                sleep_for = max(0.0, hard_reset - now)
                if sleep_for > 0:
                    logger.debug("RateLimiter '%s': Hard reset detected. Sleeping %.2fs.", self.name, sleep_for)
                    await asyncio.sleep(sleep_for)
        except Exception:
            pass

    async def _acquire_redis(self) -> None:
        redis_key = f"ratelimit:{self.name}:window"
        while True:
            await self._check_hard_reset_redis()
            
            try:
                now = time.time()
                cutoff = now - self.window_seconds
                member = f"{now}:{uuid.uuid4()}"

                pipe = self._redis.pipeline()
                pipe.zremrangebyscore(redis_key, 0, cutoff)
                pipe.zadd(redis_key, {member: now})
                pipe.zcard(redis_key)
                pipe.expire(redis_key, self.window_seconds + 5)
                
                results = await pipe.execute()
                count = results[2]  # Result of ZCARD

                if count <= self.max_requests:
                    return

                # Window full
                await self._redis.zrem(redis_key, member)

                oldest_elements = await self._redis.zrange(redis_key, 0, 0, withscores=True)
                if oldest_elements:
                    oldest_score = oldest_elements[0][1]
                    sleep_for = max(0.0, (oldest_score + self.window_seconds) - now + 0.05)
                else:
                    sleep_for = 1.0

                logger.debug("RateLimiter '%s': Redis count=%d/%d — throttling.", self.name, count, self.max_requests)
                await asyncio.sleep(max(sleep_for, 0.05))
            except Exception as e:
                logger.warning("RateLimiter '%s': Redis error (%s) — falling back to local.", self.name, e)
                await self._acquire_local()
                return

    async def _acquire_local(self) -> None:
        while True:
            now = time.time()
            sleep_for_hard = max(0.0, self._local_hard_reset - now)
            if sleep_for_hard > 0:
                logger.debug("RateLimiter '%s': Hard reset detected. Sleeping %.2fs.", self.name, sleep_for_hard)
                await asyncio.sleep(sleep_for_hard)
                continue

            async with self._lock:
                now = time.time()
                cutoff = now - self.window_seconds

                while self._timestamps and self._timestamps[0] < cutoff:
                    self._timestamps.popleft()

                if len(self._timestamps) < self.max_requests:
                    self._timestamps.append(now)
                    return

                oldest = self._timestamps[0]
                sleep_for = max(0.0, (oldest + self.window_seconds) - now + 0.05)

            logger.debug("RateLimiter '%s': window full (%d/%d) — sleeping %.2fs.", self.name, len(self._timestamps), self.max_requests, sleep_for)
            await asyncio.sleep(max(sleep_for, 0.05))

anilist_limiter = RateLimiter(max_requests=85, window_seconds=60, name="anilist")
