"""
PostgreSQL connection pool and helpers.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Optional

import asyncpg

from src.sentinel_controller.config import settings

logger = logging.getLogger(__name__)

_pool: Optional[asyncpg.Pool] = None


async def init_db() -> asyncpg.Pool:
    """Create connection pool and ensure schema exists."""
    global _pool
    if _pool is not None:
        return _pool

    _pool = await asyncpg.create_pool(
        dsn=settings.DATABASE_URL,
        min_size=1,
        max_size=10,
        command_timeout=60,
    )
    await _ensure_schema(_pool)
    logger.info("PostgreSQL pool initialized")
    return _pool


async def close_db() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("PostgreSQL pool closed")


async def get_db() -> asyncpg.Pool:
    """Return the shared pool, initializing if needed."""
    global _pool
    if _pool is None:
        return await init_db()
    return _pool


async def get_connection() -> asyncpg.pool.PoolConnectionProxy:
    pool = await get_db()
    return await pool.acquire()


async def execute(query: str, *args: Any) -> str:
    pool = await get_db()
    return await pool.execute(query, *args)


async def fetch(query: str, *args: Any) -> List[asyncpg.Record]:
    pool = await get_db()
    return await pool.fetch(query, *args)


async def fetchrow(query: str, *args: Any) -> Optional[asyncpg.Record]:
    pool = await get_db()
    return await pool.fetchrow(query, *args)


async def fetchval(query: str, *args: Any) -> Any:
    pool = await get_db()
    return await pool.fetchval(query, *args)


async def _ensure_schema(pool: asyncpg.Pool) -> None:
    """Apply initial migration if tables are missing (dev-friendly bootstrap)."""
    migration_path = Path(__file__).resolve().parents[3] / "migrations" / "001_initial.sql"
    if not migration_path.exists():
        logger.warning("Migration file not found at %s", migration_path)
        return

    async with pool.acquire() as conn:
        exists = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_name = 'target_sites'
            )
            """
        )
        if exists:
            return

        sql = migration_path.read_text(encoding="utf-8")
        await conn.execute(sql)
        logger.info("Applied migration %s", migration_path.name)
