"""Active patch endpoints + admin target management."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request

from src.sentinel_controller.api.auth import require_admin
from src.sentinel_controller.config import settings
from src.sentinel_controller.db import postgres as db
from src.sentinel_controller.models.schemas import TargetCreateRequest
from src.shared.url_safety import UnsafeProbeURLError, assert_url_matches_domain, validate_probe_url
from src.shared.utils import ensure_url, normalize_domain, utcnow_naive

router = APIRouter()


@router.get("/patches/{domain}")
async def get_active_patch(domain: str):
    domain = normalize_domain(domain)
    row = await db.fetchrow(
        """
        SELECT target_domain, patch_name, patch_config, success_rate, validated_at
        FROM active_patches
        WHERE target_domain = $1
        """,
        domain,
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"No active patch for {domain}")
    config = row["patch_config"]
    if isinstance(config, str):
        config = json.loads(config)
    return {
        "target_domain": row["target_domain"],
        "patch_name": row["patch_name"],
        "patch_config": config,
        "success_rate": float(row["success_rate"]),
        "validated_at": row["validated_at"],
    }


@router.get("/patches")
async def list_patches(limit: int = Query(default=100, le=500)):
    rows = await db.fetch(
        """
        SELECT target_domain, patch_name, patch_config, success_rate, validated_at
        FROM active_patches
        ORDER BY validated_at DESC
        LIMIT $1
        """,
        limit,
    )
    items = []
    for row in rows:
        config = row["patch_config"]
        if isinstance(config, str):
            config = json.loads(config)
        items.append(
            {
                "target_domain": row["target_domain"],
                "patch_name": row["patch_name"],
                "patch_config": config,
                "success_rate": float(row["success_rate"]),
                "validated_at": row["validated_at"],
            }
        )
    return {"patches": items, "count": len(items)}


@router.post("/admin/targets", status_code=201)
async def create_target(
    body: TargetCreateRequest,
    x_sentinel_api_key: Optional[str] = Header(default=None, alias="X-Sentinel-API-Key"),
):
    """Register a domain for continuous probing."""
    require_admin(x_sentinel_api_key)
    domain = normalize_domain(body.domain)
    url = ensure_url(body.url)

    try:
        # At registration: block obvious SSRF; if DNS is flaky offline, still
        # reject when resolution succeeds to a private IP.
        validate_probe_url(
            url,
            resolve_dns=settings.PROBE_URL_RESOLVE_DNS,
            allow_unresolved=True,
        )
        assert_url_matches_domain(url, domain)
    except UnsafeProbeURLError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    await db.execute(
        """
        INSERT INTO target_sites (domain, url, active, probe_interval_minutes, created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $5)
        ON CONFLICT (domain) DO UPDATE SET
            url = EXCLUDED.url,
            active = EXCLUDED.active,
            probe_interval_minutes = EXCLUDED.probe_interval_minutes,
            updated_at = EXCLUDED.updated_at
        """,
        domain,
        url,
        body.active,
        body.probe_interval_minutes,
        utcnow_naive(),
    )
    return {
        "domain": domain,
        "url": url,
        "active": body.active,
        "probe_interval_minutes": body.probe_interval_minutes,
        "status": "registered",
    }


@router.get("/admin/targets")
async def list_targets(
    x_sentinel_api_key: Optional[str] = Header(default=None, alias="X-Sentinel-API-Key"),
):
    require_admin(x_sentinel_api_key)
    rows = await db.fetch(
        """
        SELECT domain, url, active, probe_interval_minutes, created_at
        FROM target_sites
        ORDER BY domain
        """
    )
    return {
        "targets": [
            {
                "domain": r["domain"],
                "url": r["url"],
                "active": r["active"],
                "probe_interval_minutes": r["probe_interval_minutes"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.delete("/admin/targets/{domain}", status_code=200)
async def deactivate_target(
    domain: str,
    x_sentinel_api_key: Optional[str] = Header(default=None, alias="X-Sentinel-API-Key"),
):
    require_admin(x_sentinel_api_key)
    domain = normalize_domain(domain)
    await db.execute(
        "UPDATE target_sites SET active = false, updated_at = $2 WHERE domain = $1",
        domain,
        utcnow_naive(),
    )
    return {"domain": domain, "active": False}


@router.get("/admin/probe-nodes")
async def list_probe_nodes(
    request: Request,
    x_sentinel_api_key: Optional[str] = Header(default=None, alias="X-Sentinel-API-Key"),
):
    """List probe nodes registered in Redis."""
    require_admin(x_sentinel_api_key)
    from src.sentinel_controller.db.redis_client import get_redis

    redis = await get_redis()
    nodes = []
    # SCAN instead of KEYS to avoid blocking Redis on large fleets
    async for key in redis.scan_iter(match="probe_nodes:*", count=100):
        data = await redis.hgetall(key)
        nodes.append({"key": key, **data})
    return {"nodes": nodes, "count": len(nodes)}
