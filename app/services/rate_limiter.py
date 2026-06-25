from __future__ import annotations

import datetime as dt

import redis.asyncio as redis

from app.config import settings

_redis: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.from_url(settings.redis_url, decode_responses=True)
    return _redis


class RateLimiter:
    """Fixed-window per-minute request limiter + daily token quota tracker, both in Redis."""

    def __init__(self):
        self.r = get_redis()

    async def check_and_increment(self, telegram_id: int, limit_per_minute: int) -> tuple[bool, int]:
        """Returns (allowed, current_count)."""
        window = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M")
        key = f"ratelimit:{telegram_id}:{window}"
        count = await self.r.incr(key)
        if count == 1:
            await self.r.expire(key, 65)
        return count <= limit_per_minute, count

    async def add_tokens_used(self, telegram_id: int, tokens: int) -> int:
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
        key = f"quota:{telegram_id}:{day}"
        new_total = await self.r.incrby(key, tokens)
        if new_total == tokens:
            await self.r.expire(key, 60 * 60 * 26)
        return new_total

    async def get_tokens_used_today(self, telegram_id: int) -> int:
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
        key = f"quota:{telegram_id}:{day}"
        val = await self.r.get(key)
        return int(val) if val else 0
