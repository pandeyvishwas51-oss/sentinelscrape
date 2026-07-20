"""
Shared data models used by controller and probe nodes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class FingerprintProfile:
    """Complete fingerprint configuration for a probe."""

    # Network/Transport
    tls_stack: str = "chrome_126"  # chrome_126, python_requests, curl, custom
    http2_settings: Optional[str] = None  # chrome, firefox, custom

    # Browser Engine
    browser_engine: str = "chromium"  # chromium, firefox, camoufox, webkit
    browser_version: str = "126.0.6478.126"

    # JavaScript Environment
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    )
    viewport: Tuple[int, int] = (1920, 1080)
    language: str = "en-US"
    timezone: str = "America/New_York"
    device_memory: int = 8  # GB
    hardware_concurrency: int = 8  # CPU cores
    platform: str = "Win32"

    # Canvas/WebGL
    canvas_mode: str = "real"  # real, spoofed_intel, spoofed_nvidia, noise_injected
    webgl_renderer: Optional[str] = None  # Intel Iris Xe, NVIDIA RTX 3060, etc.
    webgl_vendor: Optional[str] = None

    # Behavioral
    behavioral_profile: str = "human"  # human, instant, jittered, random

    # Additional signals
    has_plugins: bool = True
    has_webdriver: bool = False
    cookie_enabled: bool = True
    touch_support: bool = False
    fonts_count: int = 50

    def to_dict(self) -> dict:
        data = asdict(self)
        # JSON-friendly viewport
        if isinstance(data.get("viewport"), tuple):
            data["viewport"] = list(data["viewport"])
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "FingerprintProfile":
        payload = dict(data)
        if "viewport" in payload and isinstance(payload["viewport"], list):
            payload["viewport"] = tuple(payload["viewport"])
        # Ignore unknown keys for forward compatibility
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in payload.items() if k in known}
        return cls(**filtered)


@dataclass
class ProbeResult:
    """Result of a single probe execution."""

    profile: FingerprintProfile
    success: bool
    response_type: str  # content, challenge, block, rate_limit, error
    challenge_type: Optional[str]  # turnstile, captcha, datadome, js_challenge
    latency_ms: float
    fingerprint_consistency_score: float  # 0-1, cross-signal coherence

    def to_dict(self) -> dict:
        return {
            "profile": self.profile.to_dict(),
            "success": self.success,
            "response_type": self.response_type,
            "challenge_type": self.challenge_type,
            "latency_ms": self.latency_ms,
            "fingerprint_consistency_score": self.fingerprint_consistency_score,
        }


@dataclass
class PatchCandidate:
    """A candidate patch for a detection vector."""

    name: str
    target_vector: str
    description: str
    patch_func: Any  # callable that mutates a FingerprintProfile
    config: Dict[str, Any] = field(default_factory=dict)
    success_rate: float = 0.0
    validated: bool = False

    def apply(self, profile: FingerprintProfile) -> FingerprintProfile:
        return self.patch_func(profile)


@dataclass
class DetectionChangeReport:
    """Result of drift detection on a domain's classifier."""

    detection_changed: bool
    changed_features: List[Dict[str, Any]]
    confidence: float
    recommended_action: str
