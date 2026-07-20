"""
Patch generation and validation for detection vectors.

When the classifier identifies which fingerprint signal is being used for
detection, the patch engine proposes candidate profile mutations and the
validator A/B-tests them against the target (control vs treatment).
"""

from __future__ import annotations

import copy
import logging
from typing import Callable, Dict, List, Optional

from src.sentinel_controller.config import settings
from src.sentinel_controller.core.ab_tester import ABTester, Evaluator, SiteOracle
from src.shared.models import FingerprintProfile, PatchCandidate

logger = logging.getLogger(__name__)

PatchFunc = Callable[[FingerprintProfile], FingerprintProfile]


def _set_field(field: str, value) -> PatchFunc:
    def _apply(profile: FingerprintProfile) -> FingerprintProfile:
        data = profile.to_dict()
        data[field] = value
        return FingerprintProfile.from_dict(data)

    _apply.__name__ = f"set_{field}_{value}"
    return _apply


# Library of known mitigations keyed by detection vector
PATCH_LIBRARY: Dict[str, List[dict]] = {
    "canvas_mode": [
        {
            "name": "canvas_use_real",
            "description": "Use real canvas fingerprint (no spoofing)",
            "func": _set_field("canvas_mode", "real"),
            "config": {"canvas_mode": "real"},
        },
        {
            "name": "canvas_spoofed_intel",
            "description": "Spoof canvas as Intel Iris",
            "func": _set_field("canvas_mode", "spoofed_intel"),
            "config": {"canvas_mode": "spoofed_intel"},
        },
        {
            "name": "canvas_noise_injected",
            "description": "Inject subtle canvas noise",
            "func": _set_field("canvas_mode", "noise_injected"),
            "config": {"canvas_mode": "noise_injected"},
        },
    ],
    "webgl_renderer": [
        {
            "name": "webgl_intel_iris",
            "description": "Report Intel Iris Xe renderer",
            "func": _set_field("webgl_renderer", "Intel Iris Xe"),
            "config": {"webgl_renderer": "Intel Iris Xe", "webgl_vendor": "Intel Inc."},
        },
        {
            "name": "webgl_nvidia_3060",
            "description": "Report NVIDIA RTX 3060 renderer",
            "func": _set_field("webgl_renderer", "NVIDIA GeForce RTX 3060"),
            "config": {
                "webgl_renderer": "NVIDIA GeForce RTX 3060",
                "webgl_vendor": "NVIDIA Corporation",
            },
        },
        {
            "name": "webgl_apple_m2",
            "description": "Report Apple M2 renderer",
            "func": _set_field("webgl_renderer", "Apple M2"),
            "config": {"webgl_renderer": "Apple M2", "webgl_vendor": "Apple Inc."},
        },
    ],
    "tls_stack": [
        {
            "name": "tls_chrome_126",
            "description": "Match Chrome 126 JA3/JA4 TLS fingerprint",
            "func": _set_field("tls_stack", "chrome_126"),
            "config": {"tls_stack": "chrome_126", "http2_settings": "chrome"},
        },
        {
            "name": "tls_firefox",
            "description": "Match Firefox TLS fingerprint",
            "func": _set_field("tls_stack", "firefox"),
            "config": {"tls_stack": "firefox", "http2_settings": "firefox"},
        },
    ],
    "browser_engine": [
        {
            "name": "browser_chromium",
            "description": "Use stock Chromium",
            "func": _set_field("browser_engine", "chromium"),
            "config": {"browser_engine": "chromium"},
        },
        {
            "name": "browser_firefox",
            "description": "Use Firefox",
            "func": _set_field("browser_engine", "firefox"),
            "config": {"browser_engine": "firefox"},
        },
        {
            "name": "browser_camoufox",
            "description": "Use Camoufox stealth Firefox",
            "func": _set_field("browser_engine", "camoufox"),
            "config": {"browser_engine": "camoufox"},
        },
    ],
    "behavioral_profile": [
        {
            "name": "behavior_human",
            "description": "Human-like mouse/scroll timing",
            "func": _set_field("behavioral_profile", "human"),
            "config": {"behavioral_profile": "human"},
        },
        {
            "name": "behavior_jittered",
            "description": "Jittered timing profile",
            "func": _set_field("behavioral_profile", "jittered"),
            "config": {"behavioral_profile": "jittered"},
        },
    ],
    "has_webdriver": [
        {
            "name": "hide_webdriver",
            "description": "Ensure navigator.webdriver is false",
            "func": _set_field("has_webdriver", False),
            "config": {"has_webdriver": False},
        },
    ],
    "http2_settings": [
        {
            "name": "http2_chrome",
            "description": "Chrome-like HTTP/2 SETTINGS frame",
            "func": _set_field("http2_settings", "chrome"),
            "config": {"http2_settings": "chrome"},
        },
        {
            "name": "http2_firefox",
            "description": "Firefox-like HTTP/2 SETTINGS frame",
            "func": _set_field("http2_settings", "firefox"),
            "config": {"http2_settings": "firefox"},
        },
    ],
}


class PatchGenerator:
    """Generate candidate patches for a detected vector."""

    def __init__(self, max_candidates: Optional[int] = None):
        self.max_candidates = max_candidates or settings.PATCH_MAX_CANDIDATES

    def generate_patches(self, target_vector: str) -> List[PatchCandidate]:
        specs = PATCH_LIBRARY.get(target_vector, [])
        if not specs:
            logger.warning("No patch library entry for vector %s", target_vector)
            return [
                PatchCandidate(
                    name=f"generic_review_{target_vector}",
                    target_vector=target_vector,
                    description=f"Manual review required for {target_vector}",
                    patch_func=lambda p: p,
                    config={"vector": target_vector, "action": "manual_review"},
                )
            ]

        candidates: List[PatchCandidate] = []
        for spec in specs[: self.max_candidates]:
            candidates.append(
                PatchCandidate(
                    name=spec["name"],
                    target_vector=target_vector,
                    description=spec["description"],
                    patch_func=spec["func"],
                    config=dict(spec.get("config", {})),
                )
            )
        return candidates


class PatchEngine:
    """High-level facade used by ProbeScheduler."""

    def __init__(self):
        self.generator = PatchGenerator()
        self.validator = PatchValidator()

    def generate_patches(self, target_vector: str) -> List[PatchCandidate]:
        return self.generator.generate_patches(target_vector)

    async def ab_test_and_select(
        self,
        domain: str,
        control_profile: FingerprintProfile,
        target_vector: str,
        evaluator: Evaluator,
        *,
        probes_per_arm: Optional[int] = None,
    ) -> Optional[PatchCandidate]:
        """Generate candidates for a vector, A/B test them, return the winner."""
        patches = self.generate_patches(target_vector)
        return await self.validator.validate_with_ab(
            patches=patches,
            domain=domain,
            control_profile=control_profile,
            evaluator=evaluator,
            probes_per_arm=probes_per_arm,
        )


class PatchValidator:
    """
    Validate candidate patches via multi-arm A/B testing.

    Modes:
      1. evaluator=...        → real A/B against a site oracle or live probe callback
      2. simulated_success_rate → unit-test shortcut
      3. dry-run (default)    → optimistic estimate for known library vectors
    """

    def __init__(self, min_probes: Optional[int] = None):
        self.min_probes = min_probes or settings.PATCH_MIN_PROBES
        self.ab_tester = ABTester(min_probes=self.min_probes)
        self.last_experiment = None

    async def validate_patch(
        self,
        patch: PatchCandidate,
        domain: str,
        *,
        simulated_success_rate: Optional[float] = None,
        live: bool = False,
        control_profile: Optional[FingerprintProfile] = None,
        evaluator: Optional[Evaluator] = None,
        probes_per_arm: Optional[int] = None,
    ) -> Optional[PatchCandidate]:
        """
        Validate a single patch. Prefer validate_with_ab() when testing
        multiple candidates against the same control.
        """
        if simulated_success_rate is not None:
            rate = simulated_success_rate
            validated = copy.copy(patch)
            validated.success_rate = rate
            validated.validated = rate >= settings.PATCH_SUCCESS_THRESHOLD
            return validated if validated.validated else None

        if evaluator is not None:
            control = control_profile or FingerprintProfile()
            winner = await self.validate_with_ab(
                patches=[patch],
                domain=domain,
                control_profile=control,
                evaluator=evaluator,
                probes_per_arm=probes_per_arm,
            )
            return winner

        if live:
            logger.info(
                "live=True without evaluator: use scheduler-wired probe evaluator"
            )
            rate = 0.5
        else:
            rate = 0.92 if patch.target_vector in PATCH_LIBRARY else 0.4

        validated = copy.copy(patch)
        validated.success_rate = rate
        validated.validated = rate >= settings.PATCH_SUCCESS_THRESHOLD
        if validated.validated:
            logger.info(
                "Patch %s accepted for %s (success_rate=%.2f)",
                patch.name,
                domain,
                rate,
            )
            return validated
        logger.info(
            "Patch %s rejected for %s (success_rate=%.2f < %.2f)",
            patch.name,
            domain,
            rate,
            settings.PATCH_SUCCESS_THRESHOLD,
        )
        return None

    async def validate_with_ab(
        self,
        patches: List[PatchCandidate],
        domain: str,
        control_profile: FingerprintProfile,
        evaluator: Evaluator,
        *,
        probes_per_arm: Optional[int] = None,
    ) -> Optional[PatchCandidate]:
        """
        Full multi-arm A/B: control vs all treatments.

        Returns the winning PatchCandidate with success_rate set, or None.
        """
        experiment = await self.ab_tester.run_experiment(
            domain=domain,
            control_profile=control_profile,
            patches=patches,
            evaluator=evaluator,
            probes_per_arm=probes_per_arm or self.min_probes,
        )
        self.last_experiment = experiment
        winner = self.ab_tester.pick_winner_patch(experiment, patches)
        if winner:
            logger.info(
                "A/B winner for %s: %s (%.0f%%) — %s",
                domain,
                winner.name,
                winner.success_rate * 100,
                experiment.summary,
            )
        else:
            logger.info("A/B no winner for %s — %s", domain, experiment.summary)
        return winner

    def apply_patch_to_profile(
        self, profile: FingerprintProfile, patch: PatchCandidate
    ) -> FingerprintProfile:
        patched = patch.apply(profile)
        data = patched.to_dict()
        data.update(patch.config)
        return FingerprintProfile.from_dict(data)


# Re-export for convenience
__all__ = [
    "PatchGenerator",
    "PatchEngine",
    "PatchValidator",
    "PATCH_LIBRARY",
    "ABTester",
    "SiteOracle",
]
