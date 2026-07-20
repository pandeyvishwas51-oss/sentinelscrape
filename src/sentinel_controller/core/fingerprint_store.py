"""
Fingerprint store: resolves best-known profiles per domain.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.sentinel_controller.config import settings
from src.sentinel_controller.db import postgres as db
from src.sentinel_controller.db import redis_client
from src.shared.models import FingerprintProfile
from src.shared.utils import normalize_domain, utcnow_naive

logger = logging.getLogger(__name__)


class FingerprintStore:
    """Look up, cache, and update recommended fingerprints per domain."""

    async def get_fingerprint(
        self,
        domain: str,
        min_success_rate: float = 0.0,
        preferred_browser: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        domain = normalize_domain(domain)
        cache_key = f"{redis_client.FINGERPRINT_CACHE_PREFIX}{domain}"

        try:
            cached = await redis_client.cache_get(cache_key)
            if cached and cached.get("estimated_success_rate", 0) >= min_success_rate:
                if preferred_browser:
                    engine = cached.get("recommended_profile", {}).get("browser_engine")
                    if engine and engine != preferred_browser:
                        pass  # fall through to DB for preferred browser
                    else:
                        return cached
                else:
                    return cached
        except Exception as e:
            logger.debug("Cache miss/error for %s: %s", domain, e)

        # 1) Active patch + historical best profile
        try:
            active_patch = await db.fetchrow(
                """
                SELECT patch_name, patch_config, success_rate, validated_at
                FROM active_patches
                WHERE target_domain = $1
                """,
                domain,
            )

            history = await db.fetchrow(
                """
                SELECT profile, success_rate, created_at
                FROM fingerprint_history
                WHERE target_domain = $1 AND active = true
                ORDER BY success_rate DESC NULLS LAST, created_at DESC
                LIMIT 1
                """,
                domain,
            )

            # Fallback: derive from recent successful probes
            if history is None:
                history = await db.fetchrow(
                    """
                    SELECT profile, AVG(CASE WHEN success THEN 1.0 ELSE 0.0 END) as success_rate,
                           MAX(created_at) as created_at
                    FROM probe_results
                    WHERE target_domain = $1
                    GROUP BY profile
                    HAVING AVG(CASE WHEN success THEN 1.0 ELSE 0.0 END) >= $2
                    ORDER BY success_rate DESC, COUNT(*) DESC
                    LIMIT 1
                    """,
                    domain,
                    min_success_rate,
                )

            if history is None and active_patch is None:
                # Default profile for known seeded targets
                if domain in {"httpbin.org", "example.com"}:
                    profile = FingerprintProfile()
                    result = self._build_response(
                        domain=domain,
                        profile=profile.to_dict(),
                        active_patch=None,
                        success_rate=0.99,
                        detection_status="stable",
                        confidence=0.5,
                    )
                    try:
                        await redis_client.cache_set(cache_key, result)
                    except Exception:
                        pass
                    return result
                return None

            profile_data: dict
            success_rate: float
            if history is not None:
                profile_data = history["profile"]
                if isinstance(profile_data, str):
                    profile_data = json.loads(profile_data)
                success_rate = float(history["success_rate"] or 0.0)
            else:
                profile_data = FingerprintProfile().to_dict()
                success_rate = float(active_patch["success_rate"]) if active_patch else 0.0

            if preferred_browser:
                profile_data = dict(profile_data)
                profile_data["browser_engine"] = preferred_browser

            if success_rate < min_success_rate and history is not None:
                return None

            patch_dict = None
            if active_patch:
                cfg = active_patch["patch_config"]
                if isinstance(cfg, str):
                    cfg = json.loads(cfg)
                patch_dict = {
                    "name": active_patch["patch_name"],
                    "config": cfg,
                    "success_rate": float(active_patch["success_rate"]),
                }
                # Apply patch config onto profile
                if isinstance(cfg, dict):
                    profile_data = {**profile_data, **cfg}

            # Detection status from recent alerts
            alert = await db.fetchrow(
                """
                SELECT created_at FROM detection_alerts
                WHERE target_domain = $1 AND resolved = false
                ORDER BY created_at DESC LIMIT 1
                """,
                domain,
            )
            if alert:
                status = "under_investigation"
            elif active_patch:
                status = "changed_recently"
            else:
                status = "stable"

            result = self._build_response(
                domain=domain,
                profile=profile_data,
                active_patch=patch_dict,
                success_rate=success_rate if success_rate > 0 else (
                    float(active_patch["success_rate"]) if active_patch else 0.8
                ),
                detection_status=status,
                confidence=min(1.0, max(0.1, success_rate)),
            )

            try:
                await redis_client.cache_set(cache_key, result)
            except Exception:
                pass
            return result

        except Exception as e:
            logger.exception("get_fingerprint failed for %s: %s", domain, e)
            return None

    async def get_history(self, domain: str, limit: int = 50) -> List[Dict[str, Any]]:
        domain = normalize_domain(domain)
        try:
            rows = await db.fetch(
                """
                SELECT profile, success_rate, active, created_at
                FROM fingerprint_history
                WHERE target_domain = $1
                ORDER BY created_at DESC
                LIMIT $2
                """,
                domain,
                limit,
            )
            history = []
            for row in rows:
                profile = row["profile"]
                if isinstance(profile, str):
                    profile = json.loads(profile)
                history.append(
                    {
                        "profile": profile,
                        "success_rate": float(row["success_rate"] or 0.0),
                        "active": row["active"],
                        "created_at": row["created_at"].isoformat()
                        if row["created_at"]
                        else None,
                    }
                )
            return history
        except Exception as e:
            logger.exception("get_history failed for %s: %s", domain, e)
            return []

    async def upsert_fingerprint(
        self,
        domain: str,
        profile: dict,
        success_rate: float,
        activate: bool = True,
    ) -> None:
        domain = normalize_domain(domain)
        if activate:
            await db.execute(
                """
                UPDATE fingerprint_history
                SET active = false
                WHERE target_domain = $1 AND active = true
                """,
                domain,
            )
        await db.execute(
            """
            INSERT INTO fingerprint_history (target_domain, profile, success_rate, active, created_at)
            VALUES ($1, $2::jsonb, $3, $4, $5)
            """,
            domain,
            json.dumps(profile),
            success_rate,
            activate,
            utcnow_naive(),
        )
        # Invalidate cache
        try:
            redis = await redis_client.get_redis()
            await redis.delete(f"{redis_client.FINGERPRINT_CACHE_PREFIX}{domain}")
        except Exception:
            pass

    def _build_response(
        self,
        domain: str,
        profile: dict,
        active_patch: Optional[dict],
        success_rate: float,
        detection_status: str,
        confidence: float,
    ) -> Dict[str, Any]:
        return {
            "domain": domain,
            "recommended_profile": profile,
            "active_patch": active_patch,
            "detection_status": detection_status,
            "last_updated": datetime.utcnow(),
            "confidence": confidence,
            "estimated_success_rate": success_rate,
        }
