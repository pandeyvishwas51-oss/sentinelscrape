"""Pydantic API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class FingerprintRequest(BaseModel):
    target_domain: str = Field(..., description="Domain to get fingerprint for", examples=["example.com"])
    required_success_rate: float = Field(
        default=0.95, ge=0.0, le=1.0, description="Minimum acceptable success rate"
    )
    preferred_browser: Optional[str] = Field(
        default=None, description="Preferred browser engine"
    )


class FingerprintResponse(BaseModel):
    domain: str
    recommended_profile: dict = Field(..., description="Complete fingerprint profile to use")
    active_patch: Optional[dict] = Field(None, description="Currently active patch for this domain")
    detection_status: str = Field(
        ..., description="stable | changed_recently | under_investigation"
    )
    last_updated: datetime
    confidence: float = Field(..., ge=0.0, le=1.0)
    estimated_success_rate: float = Field(..., ge=0.0, le=1.0)


class FingerprintBatchRequest(BaseModel):
    domains: List[str] = Field(..., max_length=100)


class TargetCreateRequest(BaseModel):
    domain: str
    url: str
    active: bool = True
    probe_interval_minutes: int = Field(default=5, ge=1, le=1440)


class TargetResponse(BaseModel):
    domain: str
    url: str
    active: bool
    probe_interval_minutes: int
    created_at: Optional[datetime] = None


class DetectionAlertResponse(BaseModel):
    id: int
    target_domain: str
    changed_features: Any
    confidence: float
    recommended_action: Optional[str]
    resolved: bool
    created_at: datetime


class PatchResponse(BaseModel):
    target_domain: str
    patch_name: str
    patch_config: Dict[str, Any]
    success_rate: float
    validated_at: datetime


class DetectionStatusResponse(BaseModel):
    domain: str
    is_trained: bool
    sample_estimate: int
    top_features: List[Dict[str, Any]]
    last_analysis_at: Optional[datetime] = None
