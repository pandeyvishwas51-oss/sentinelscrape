"""Shared utilities."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse


def utcnow() -> datetime:
    """Timezone-aware UTC now (preferred over datetime.utcnow)."""
    return datetime.now(timezone.utc)


def utcnow_naive() -> datetime:
    """Naive UTC datetime for DB columns that store TIMESTAMP WITHOUT TIME ZONE."""
    return datetime.utcnow()


def setup_logging(level: str = "INFO") -> logging.Logger:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    return logging.getLogger("sentinelscrape")


def normalize_domain(domain_or_url: str) -> str:
    """Extract bare domain from URL or domain string."""
    value = domain_or_url.strip().lower()
    if "://" in value:
        parsed = urlparse(value)
        host = parsed.netloc or parsed.path
    else:
        host = value.split("/")[0]
    # strip port
    host = host.split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def ensure_url(domain_or_url: str, default_scheme: str = "https") -> str:
    """Ensure a full URL for probing."""
    value = domain_or_url.strip()
    if not re.match(r"^https?://", value, re.I):
        return f"{default_scheme}://{value}"
    return value


def stable_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def safe_json_loads(data: Any, default: Optional[Any] = None) -> Any:
    if data is None:
        return default
    if isinstance(data, (dict, list)):
        return data
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    try:
        return json.loads(data)
    except (TypeError, json.JSONDecodeError):
        return default
