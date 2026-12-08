"""
SmartHire AI — Redis Client

Provides:
- Async Redis connection (aioredis via redis-py v5)
- Cache get/set/delete helpers with TTL support
- JSON serialization/deserialization for cached objects
- Health check
"""

import json
import time
from collections import OrderedDict
from fnmatch import fnmatch
from typing import Any, Optional

import structlog
from redis.asyncio import Redis, from_url

from app.core.config import settings

logger = structlog.get_logger(__name__)

# ── Module-level client (initialized on startup) ──────────────────────────────
_redis_client: Optional[Redis] = None
_MAX_MEM_CACHE = 500
_MEM_CACHE: "OrderedDict[str, tuple[float, str]]" = OrderedDict()


def _mem_get(key: str) -> Optional[Any]:
    entry = _MEM_CACHE.get(key)
    if not entry:
        return None
    expires_at, raw = entry
    if time.monotonic() > expires_at:
        _MEM_CACHE.pop(key, None)
        return None
    _MEM_CACHE.move_to_end(key)
    return json.loads(raw)


def _mem_set(key: str, value: Any, ttl: int) -> None:
    raw = json.dumps(value, default=str)
    _MEM_CACHE[key] = (time.monotonic() + max(1, ttl), raw)
    _MEM_CACHE.move_to_end(key)
    while len(_MEM_CACHE) > _MAX_MEM_CACHE:
        _MEM_CACHE.popitem(last=False)


async def init_redis() -> None:
    """Initialize the Redis connection. Called on application startup.

    Failure is non-fatal: the app starts in a degraded state (no caching,
    no Celery result backend) but health/API endpoints remain available.
    """
    global _redis_client
    try:
        _redis_client = await from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_timeout=5,
            socket_connect_timeout=5,
            retry_on_timeout=True,
            health_check_interval=30,
        )
        await _redis_client.ping()
        # Redis URLs contain credentials; never put them in application logs.
        logger.info("Redis connection established")
    except Exception as e:
        # Log but do NOT re-raise: app starts in degraded mode without Redis.
        # Cache operations return None/False gracefully; auth tokens degrade.
        logger.warning(
            "Redis unavailable at startup — running without cache",
            error=str(e),
        )
        _redis_client = None


async def close_redis() -> None:
    """Close the Redis connection. Called on application shutdown."""
    global _redis_client
    if _redis_client:
        await _redis_client.aclose()
        _redis_client = None
        logger.info("Redis connection closed")


def get_redis() -> Redis:
    """Return the active Redis client. Raises RuntimeError if not initialized."""
    if _redis_client is None:
        raise RuntimeError("Redis client not initialized. Call init_redis() first.")
    return _redis_client


# ── Cache Helpers ─────────────────────────────────────────────────────────────

async def cache_get(key: str) -> Optional[Any]:
    """Retrieve a value from Redis cache, falling back to in-memory TTL cache."""
    try:
        if _redis_client is not None:
            raw = await _redis_client.get(key)
            if raw is not None:
                return json.loads(raw)
    except Exception as e:
        logger.warning("Cache get failed", key=key, error=str(e))
    return _mem_get(key)


async def cache_set(
    key: str,
    value: Any,
    ttl: int = settings.CACHE_TTL_SECONDS,
) -> bool:
    """Store a value in Redis cache (and local fallback memory cache) with TTL."""
    _mem_set(key, value, ttl)
    try:
        if _redis_client is not None:
            serialized = json.dumps(value, default=str)
            await _redis_client.setex(key, ttl, serialized)
            return True
    except Exception as e:
        logger.warning("Cache set failed", key=key, error=str(e))
    return False


async def cache_delete(key: str) -> bool:
    """Delete a key from Redis and fallback memory cache."""
    _MEM_CACHE.pop(key, None)
    try:
        if _redis_client is not None:
            await _redis_client.delete(key)
            return True
    except Exception as e:
        logger.warning("Cache delete failed", key=key, error=str(e))
    return False


async def cache_delete_pattern(pattern: str) -> int:
    """Delete all keys matching a pattern from Redis and fallback memory cache."""
    for mem_key in [k for k in list(_MEM_CACHE.keys()) if fnmatch(k, pattern)]:
        _MEM_CACHE.pop(mem_key, None)
    try:
        if _redis_client is not None:
            keys = await _redis_client.keys(pattern)
            if keys:
                return await _redis_client.delete(*keys)
    except Exception as e:
        logger.warning("Cache pattern delete failed", pattern=pattern, error=str(e))
    return 0


# ── Token Storage (Refresh Tokens) ───────────────────────────────────────────

async def store_refresh_token(user_id: str, token: str) -> None:
    """Store a refresh token in Redis with 7-day TTL."""
    key = f"auth:refresh:{user_id}"
    ttl = settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 3600
    await cache_set(key, token, ttl=ttl)


async def get_refresh_token(user_id: str) -> Optional[str]:
    """Retrieve the stored refresh token for a user."""
    key = f"auth:refresh:{user_id}"
    return await cache_get(key)


async def revoke_refresh_token(user_id: str) -> None:
    """Invalidate a user's refresh token (logout)."""
    key = f"auth:refresh:{user_id}"
    await cache_delete(key)


# ── Health Check ──────────────────────────────────────────────────────────────

async def get_redis_status() -> bool:
    """Ping Redis. Returns True if reachable."""
    try:
        client = get_redis()
        result = await client.ping()
        return result is True
    except Exception as e:
        logger.error("Redis health check failed", error=str(e))
        return False
