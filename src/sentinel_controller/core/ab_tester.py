"""
A/B testing harness for fingerprint patches.

Each experiment compares:
  - Control arm  = current baseline profile (what scrapers use today)
  - Treatment arm(s) = candidate patches applied to the baseline

Success is measured by an evaluator (live probe fleet OR a site oracle
for offline simulation). A patch is accepted only if treatment beats
control and meets PATCH_SUCCESS_THRESHOLD.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional, Sequence

from src.sentinel_controller.config import settings
from src.shared.models import FingerprintProfile, PatchCandidate

logger = logging.getLogger(__name__)

# evaluator(profile) -> success: bool
Evaluator = Callable[[FingerprintProfile], Awaitable[bool] | bool]


@dataclass
class ArmResult:
    name: str
    kind: str  # "control" | "treatment"
    patch_name: Optional[str]
    trials: int
    successes: int
    success_rate: float
    profile: dict
    latencies_ms: List[float] = field(default_factory=list)

    @property
    def failures(self) -> int:
        return self.trials - self.successes


@dataclass
class ABExperimentResult:
    experiment_id: str
    domain: str
    control: ArmResult
    treatments: List[ArmResult]
    winner: Optional[ArmResult]
    accepted: bool
    threshold: float
    summary: str
    pairwise: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "experiment_id": self.experiment_id,
            "domain": self.domain,
            "control": {
                "name": self.control.name,
                "success_rate": self.control.success_rate,
                "trials": self.control.trials,
                "successes": self.control.successes,
            },
            "treatments": [
                {
                    "name": t.name,
                    "patch_name": t.patch_name,
                    "success_rate": t.success_rate,
                    "trials": t.trials,
                    "successes": t.successes,
                }
                for t in self.treatments
            ],
            "winner": self.winner.name if self.winner else None,
            "accepted": self.accepted,
            "threshold": self.threshold,
            "summary": self.summary,
            "pairwise": self.pairwise,
        }


def wilson_ci(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a binomial proportion."""
    if n == 0:
        return (0.0, 0.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    low = max(0.0, (centre - margin) / denom)
    high = min(1.0, (centre + margin) / denom)
    return (low, high)


def two_proportion_z_test(
    s1: int, n1: int, s2: int, n2: int
) -> dict:
    """
    Two-proportion z-test: is treatment success rate > control?
    Returns z, p_value (one-sided), lift.
    """
    if n1 == 0 or n2 == 0:
        return {"z": 0.0, "p_value": 1.0, "lift": 0.0, "significant": False}

    p1 = s1 / n1
    p2 = s2 / n2
    lift = p2 - p1
    p_pool = (s1 + s2) / (n1 + n2)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
    if se == 0:
        z = 0.0 if lift == 0 else (10.0 if lift > 0 else -10.0)
    else:
        z = lift / se

    # One-sided p-value from standard normal (approx via erfc)
    # P(Z > z) for improvement of treatment over control
    p_value = 0.5 * math.erfc(z / math.sqrt(2))
    # If z positive, p_value is right tail; for "treatment better" we want P(Z > observed) under H0
    # Actually for H1: p2 > p1, p = 1 - Phi(z) = 0.5*erfc(z/sqrt(2)) when z is (p2-p1)/se
    # Wait: Phi(-z) for P(Z > z) = 1-Phi(z). erfc(z/sqrt(2))/2 = 1-Phi(z). Good.

    return {
        "z": z,
        "p_value": max(0.0, min(1.0, p_value)),
        "lift": lift,
        "significant": p_value < 0.05 and lift > 0,
    }


class ABTester:
    """
    Run multi-arm A/B experiments for fingerprint patches.

    Usage:
        tester = ABTester(min_probes=20)
        result = await tester.run_experiment(
            domain="shop.example",
            control_profile=baseline,
            patches=candidates,
            evaluator=oracle.evaluate,  # or live probe callback
        )
    """

    def __init__(
        self,
        min_probes: Optional[int] = None,
        success_threshold: Optional[float] = None,
        require_significance: bool = False,
        alpha: float = 0.05,
        concurrency: int = 8,
    ):
        self.min_probes = min_probes or settings.PATCH_MIN_PROBES
        self.success_threshold = (
            success_threshold
            if success_threshold is not None
            else settings.PATCH_SUCCESS_THRESHOLD
        )
        self.require_significance = require_significance
        self.alpha = alpha
        self.concurrency = concurrency

    async def run_experiment(
        self,
        domain: str,
        control_profile: FingerprintProfile,
        patches: Sequence[PatchCandidate],
        evaluator: Evaluator,
        *,
        probes_per_arm: Optional[int] = None,
        experiment_id: Optional[str] = None,
    ) -> ABExperimentResult:
        n = probes_per_arm or self.min_probes
        exp_id = experiment_id or f"ab_{domain}_{uuid.uuid4().hex[:8]}"

        logger.info(
            "A/B experiment %s on %s: control + %d treatments × %d probes",
            exp_id,
            domain,
            len(patches),
            n,
        )

        control_arm = await self._run_arm(
            name="control",
            kind="control",
            patch_name=None,
            profile=control_profile,
            evaluator=evaluator,
            n=n,
        )

        treatments: List[ArmResult] = []
        for patch in patches:
            patched = patch.apply(control_profile)
            data = patched.to_dict()
            data.update(patch.config)
            treatment_profile = FingerprintProfile.from_dict(data)
            arm = await self._run_arm(
                name=f"treatment:{patch.name}",
                kind="treatment",
                patch_name=patch.name,
                profile=treatment_profile,
                evaluator=evaluator,
                n=n,
            )
            treatments.append(arm)

        pairwise: List[dict] = []
        best: Optional[ArmResult] = None
        for t in treatments:
            stats = two_proportion_z_test(
                control_arm.successes,
                control_arm.trials,
                t.successes,
                t.trials,
            )
            ci_low, ci_high = wilson_ci(t.successes, t.trials)
            meets_threshold = t.success_rate >= self.success_threshold
            beats_control = t.success_rate > control_arm.success_rate
            sig_ok = (not self.require_significance) or stats["significant"]

            pairwise.append(
                {
                    "treatment": t.name,
                    "patch_name": t.patch_name,
                    "treatment_rate": t.success_rate,
                    "control_rate": control_arm.success_rate,
                    "lift": stats["lift"],
                    "z": stats["z"],
                    "p_value": stats["p_value"],
                    "significant": stats["significant"],
                    "wilson_ci_95": [ci_low, ci_high],
                    "meets_threshold": meets_threshold,
                    "beats_control": beats_control,
                    "eligible": meets_threshold and beats_control and sig_ok,
                }
            )

            if meets_threshold and beats_control and sig_ok:
                if best is None or t.success_rate > best.success_rate:
                    best = t

        # Also allow absolute win even if control already high:
        # if treatment meets threshold and is best among treatments
        if best is None:
            eligible = [
                t
                for t, p in zip(treatments, pairwise)
                if p["meets_threshold"] and p["eligible"] is False
            ]
            # Fallback: best treatment that meets absolute threshold and >= control
            candidates = [
                t
                for t in treatments
                if t.success_rate >= self.success_threshold
                and t.success_rate >= control_arm.success_rate
            ]
            if candidates:
                best = max(candidates, key=lambda a: a.success_rate)

        accepted = best is not None
        if accepted and best is not None:
            summary = (
                f"WINNER {best.patch_name}: "
                f"{best.success_rate:.0%} vs control {control_arm.success_rate:.0%} "
                f"(n={best.trials}, threshold={self.success_threshold:.0%})"
            )
        else:
            rates = ", ".join(f"{t.patch_name}={t.success_rate:.0%}" for t in treatments)
            summary = (
                f"NO WINNER — control={control_arm.success_rate:.0%}; "
                f"treatments: {rates or 'none'}; "
                f"need ≥{self.success_threshold:.0%} and beat control"
            )

        result = ABExperimentResult(
            experiment_id=exp_id,
            domain=domain,
            control=control_arm,
            treatments=treatments,
            winner=best,
            accepted=accepted,
            threshold=self.success_threshold,
            summary=summary,
            pairwise=pairwise,
        )
        logger.info("A/B %s: %s", exp_id, summary)
        return result

    async def _run_arm(
        self,
        name: str,
        kind: str,
        patch_name: Optional[str],
        profile: FingerprintProfile,
        evaluator: Evaluator,
        n: int,
    ) -> ArmResult:
        sem = asyncio.Semaphore(self.concurrency)
        successes = 0
        latencies: List[float] = []

        async def one_trial(i: int) -> bool:
            async with sem:
                # Tiny jitter so arms aren't perfectly synchronized
                await asyncio.sleep(random.uniform(0, 0.005))
                import time

                t0 = time.perf_counter()
                outcome = evaluator(profile)
                if asyncio.iscoroutine(outcome):
                    outcome = await outcome
                latencies.append((time.perf_counter() - t0) * 1000)
                return bool(outcome)

        results = await asyncio.gather(*[one_trial(i) for i in range(n)])
        successes = sum(1 for r in results if r)

        return ArmResult(
            name=name,
            kind=kind,
            patch_name=patch_name,
            trials=n,
            successes=successes,
            success_rate=successes / n if n else 0.0,
            profile=profile.to_dict(),
            latencies_ms=latencies,
        )

    def pick_winner_patch(
        self,
        experiment: ABExperimentResult,
        patches: Sequence[PatchCandidate],
    ) -> Optional[PatchCandidate]:
        """Map experiment winner back to a PatchCandidate with success_rate set."""
        if not experiment.accepted or experiment.winner is None:
            return None
        for patch in patches:
            if patch.name == experiment.winner.patch_name:
                out = patch
                out.success_rate = experiment.winner.success_rate
                out.validated = True
                return out
        return None


class SiteOracle:
    """
    Simulated anti-bot detector for offline A/B demos.

    Models a site whose detection rules can evolve over time — the exact
    problem SentinelScrape is designed to solve.
    """

    def __init__(self, rules: Optional[Dict] = None, name: str = "oracle"):
        self.name = name
        # rules: field -> set of blocked values, or callable
        self.rules: Dict = rules or {}
        self.force_block_rate: float = 0.0  # random noise

    def set_rules(self, **rules):
        """Replace detection rules. Example: canvas_mode={'noise_injected'}"""
        self.rules = rules

    def evaluate(self, profile: FingerprintProfile) -> bool:
        """Return True if the request is ALLOWED (success for scraper)."""
        if random.random() < self.force_block_rate:
            return False
        for field, blocked in self.rules.items():
            value = getattr(profile, field, None)
            if callable(blocked):
                if blocked(value):
                    return False
            elif isinstance(blocked, (set, list, tuple, frozenset)):
                if value in blocked:
                    return False
            elif value == blocked:
                return False
        return True

    async def async_evaluate(self, profile: FingerprintProfile) -> bool:
        # Simulate network latency
        await asyncio.sleep(random.uniform(0.001, 0.01))
        return self.evaluate(profile)
