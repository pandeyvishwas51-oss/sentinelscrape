"""Fingerprint API endpoints."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, HTTPException, Query, Request

from src.sentinel_controller.core.fingerprint_store import FingerprintStore
from src.sentinel_controller.models.schemas import (
    FingerprintBatchRequest,
    FingerprintRequest,
    FingerprintResponse,
)

router = APIRouter()


def _store(request: Request) -> FingerprintStore:
    store = getattr(request.app.state, "fingerprint_store", None)
    if store is None:
        store = FingerprintStore()
    return store


@router.post("/fingerprint", response_model=FingerprintResponse)
async def get_fingerprint(request_body: FingerprintRequest, request: Request):
    """
    Get the best-known fingerprint profile for a target domain.

    This is the PRIMARY API that scrapers call before crawling.
    """
    fingerprint_store = _store(request)
    result = await fingerprint_store.get_fingerprint(
        domain=request_body.target_domain,
        min_success_rate=request_body.required_success_rate,
        preferred_browser=request_body.preferred_browser,
    )

    if not result:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No fingerprint available for {request_body.target_domain}. "
                "Domain may not have been probed yet."
            ),
        )
    return result


@router.post("/fingerprint/batch", response_model=List[FingerprintResponse])
async def get_fingerprint_batch(request_body: FingerprintBatchRequest, request: Request):
    """Batch fingerprint lookup for multiple domains."""
    fingerprint_store = _store(request)
    results = []
    for domain in request_body.domains:
        fp = await fingerprint_store.get_fingerprint(domain=domain, min_success_rate=0.0)
        if fp:
            results.append(fp)
    return results


@router.get("/fingerprint/{domain}/history")
async def get_fingerprint_history(
    domain: str,
    request: Request,
    limit: int = Query(default=50, le=500),
):
    """Get historical fingerprint changes for a domain."""
    fingerprint_store = _store(request)
    history = await fingerprint_store.get_history(domain=domain, limit=limit)
    return {"domain": domain, "history": history, "count": len(history)}
