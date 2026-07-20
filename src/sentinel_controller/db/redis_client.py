"""
Redis connection, job queue helpers, and cache.
"""

from __future__ import annotations

import json
import logging
from typing import Any, List, Optional

from redis import asyncio as aioredis

from src.sentinel_controller.config import settings

logger = logging.getLogger(__name__)

_redis: Optional[aioredis.Redis] = None

PROBE_JOBS_KEY = "probe_jobs"
PROBE_RESULTS_KEY = "probe_results"
FINGERPRINT_CACHE_PREFIX = "fp:"
LAST_PROBE_PREFIX = "last_probe:"
PROBE_NODE_PREFIX = "probe_nodes:"


async def init_redis() -> aioredis.Redis:
    global _redis
    if _redis is not None:
        return _redis

    _redis = aioredis.from_url(
        settings.REDIS_URL,
        encoding="utf-8",
        decode_responses=True,
    )
    await _redis.ping()
    logger.info("Redis connected")
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None
        logger.info("Redis closed")


async def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        return await init_redis()
    return _redis


async def enqueue_probe_job(job: dict) -> None:
    redis = await get_redis()
    await redis.lpush(PROBE_JOBS_KEY, json.dumps(job))


async def dequeue_probe_job(timeout: int = 5) -> Optional[dict]:
    redis = await get_redis()
    result = await redis.brpop(PROBE_JOBS_KEY, timeout=timeout)
    if not result:
        return None
    _, data = result
    return json.loads(data)


async def push_probe_result(result: dict) -> None:
    redis = await get_redis()
    await redis.lpush(PROBE_RESULTS_KEY, json.dumps(result))


async def pop_probe_results(max_items: int = 100, timeout: int = 1) -> List[dict]:
    redis = await get_redis()
    items: List[dict] = []
    for _ in range(max_items):
        result = await redis.brpop(PROBE_RESULTS_KEY, timeout=timeout if not items else 0)
        if not result:
            break
        _, data = result
        items.append(json.loads(data))
    return items


async def cache_set(key: str, value: Any, ttl: Optional[int] = None) -> None:
    redis = await get_redis()
    ttl = ttl if ttl is not None else settings.FINGERPRINT_CACHE_TTL_SECONDS
    await redis.set(key, json.dumps(value, default=str), ex=ttl)


async def cache_get(key: str) -> Optional[Any]:
    redis = await get_redis()
    raw = await redis.get(key)
    if raw is None:
        return None
    return json.loads(raw)


async def publish(channel: str, message: dict) -> None:
    redis = await get_redis()
    await redis.publish(channel, json.dumps(message, default=str))
