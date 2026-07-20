"""Detection analysis and alert endpoints."""

from __future__ import annotations

import json
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from src.sentinel_controller.db import postgres as db
from src.shared.utils import normalize_domain

router = APIRouter()


@router.get("/detections/{domain}")
async def get_detection_status(domain: str, request: Request):
    """Return classifier / analysis status for a domain."""
    domain = normalize_domain(domain)
    analysis = await db.fetchrow(
        """
        SELECT last_analysis_at, model_version
        FROM detection_analysis
        WHERE target_domain = $1
        """,
        domain,
    )
    sample_count = await db.fetchval(
        "SELECT COUNT(*) FROM probe_results WHERE target_domain = $1",
        domain,
    )

    classifiers = getattr(request.app.state, "probe_scheduler", None)
    is_trained = False
    top_features: List[Any] = []
    if classifiers and domain in getattr(classifiers, "classifiers", {}):
        clf = classifiers.classifiers[domain]
        is_trained = clf.is_trained
        top_features = clf.top_features(5)

    return {
        "domain": domain,
        "is_trained": is_trained,
        "sample_estimate": int(sample_count or 0),
        "top_features": top_features,
        "last_analysis_at": analysis["last_analysis_at"] if analysis else None,
        "model_version": analysis["model_version"] if analysis else None,
    }


@router.get("/detections/{domain}/alerts")
async def list_detection_alerts(
    domain: str,
    resolved: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, le=200),
):
    domain = normalize_domain(domain)
    if resolved is None:
        rows = await db.fetch(
            """
            SELECT id, target_domain, changed_features, confidence,
                   recommended_action, resolved, created_at
            FROM detection_alerts
            WHERE target_domain = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            domain,
            limit,
        )
    else:
        rows = await db.fetch(
            """
            SELECT id, target_domain, changed_features, confidence,
                   recommended_action, resolved, created_at
            FROM detection_alerts
            WHERE target_domain = $1 AND resolved = $2
            ORDER BY created_at DESC
            LIMIT $3
            """,
            domain,
            resolved,
            limit,
        )

    alerts = []
    for row in rows:
        features = row["changed_features"]
        if isinstance(features, str):
            features = json.loads(features)
        alerts.append(
            {
                "id": row["id"],
                "target_domain": row["target_domain"],
                "changed_features": features,
                "confidence": float(row["confidence"]),
                "recommended_action": row["recommended_action"],
                "resolved": row["resolved"],
                "created_at": row["created_at"],
            }
        )
    return {"domain": domain, "alerts": alerts, "count": len(alerts)}


@router.post("/detections/{domain}/alerts/{alert_id}/resolve")
async def resolve_alert(domain: str, alert_id: int):
    domain = normalize_domain(domain)
    result = await db.execute(
        """
        UPDATE detection_alerts
        SET resolved = true
        WHERE id = $1 AND target_domain = $2
        """,
        alert_id,
        domain,
    )
    if result.endswith("0"):
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"status": "resolved", "alert_id": alert_id}
