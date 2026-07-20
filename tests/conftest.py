"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from src.shared.models import FingerprintProfile, ProbeResult


@pytest.fixture
def sample_profile() -> FingerprintProfile:
    return FingerprintProfile(
        tls_stack="chrome_126",
        browser_engine="chromium",
        canvas_mode="real",
        webgl_renderer="Intel Iris Xe",
        behavioral_profile="human",
    )


@pytest.fixture
def synthetic_results() -> list[ProbeResult]:
    """100 results where webgl_renderer is the clear detection signal."""
    results = []
    for i in range(100):
        is_real = i % 2 == 0
        profile = FingerprintProfile(
            webgl_renderer="Intel Iris Xe" if is_real else "FakeGPU",
            browser_engine="chromium",
            canvas_mode="real",
            behavioral_profile="human",
        )
        results.append(
            ProbeResult(
                profile=profile,
                success=is_real,
                response_type="content" if is_real else "block",
                challenge_type=None,
                latency_ms=500.0,
                fingerprint_consistency_score=1.0 if is_real else 0.3,
            )
        )
    return results
