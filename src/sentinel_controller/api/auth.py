"""Admin API authentication helpers."""

from __future__ import annotations

import logging
import secrets
from typing import Optional

from fastapi import HTTPException

from src.sentinel_controller.config import settings

logger = logging.getLogger(__name__)


def require_admin(api_key: Optional[str]) -> None:
    """
    Gate admin endpoints.

    Behavior:
      - If ADMIN_API_KEY is configured: require a matching X-Sentinel-API-Key
        (constant-time compare).
      - If ADMIN_API_KEY is empty and ALLOW_UNAUTHENTICATED_ADMIN is True
        (local/dev default): allow, but log a warning once per process.
      - If ADMIN_API_KEY is empty and ALLOW_UNAUTHENTICATED_ADMIN is False
        (recommended for production): reject with 503 so misconfiguration
        fails closed instead of leaving admin open.
    """
    expected = (settings.ADMIN_API_KEY or "").strip()

    if not expected:
        if settings.ALLOW_UNAUTHENTICATED_ADMIN:
            _warn_open_admin_once()
            return
        raise HTTPException(
            status_code=503,
            detail=(
                "Admin API is locked: set ADMIN_API_KEY or explicitly enable "
                "ALLOW_UNAUTHENTICATED_ADMIN=true for local development only."
            ),
        )

    provided = (api_key or "").strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid admin API key")


_warned_open_admin = False


def _warn_open_admin_once() -> None:
    global _warned_open_admin
    if _warned_open_admin:
        return
    _warned_open_admin = True
    logger.warning(
        "ADMIN_API_KEY is not set and ALLOW_UNAUTHENTICATED_ADMIN=true — "
        "admin endpoints are open. Set ADMIN_API_KEY for any shared/prod deploy."
    )
