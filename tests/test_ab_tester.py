"""Tests for multi-arm A/B patch validation."""

from __future__ import annotations

import pytest

from src.sentinel_controller.core.ab_tester import (
    ABTester,
    SiteOracle,
    two_proportion_z_test,
    wilson_ci,
)
from src.sentinel_controller.core.patch_engine import PatchEngine, PatchGenerator
from src.shared.models import FingerprintProfile, PatchCandidate


def test_wilson_ci_bounds():
    low, high = wilson_ci(90, 100)
    assert 0 <= low < 0.9 < high <= 1.0


def test_z_test_detects_improvement():
    stats = two_proportion_z_test(s1=5, n1=100, s2=95, n2=100)
    assert stats["lift"] > 0.5
    assert stats["significant"] is True
    assert stats["p_value"] < 0.05


def test_z_test_no_diff():
    stats = two_proportion_z_test(s1=50, n1=100, s2=50, n2=100)
    assert abs(stats["lift"]) < 1e-9
    assert stats["significant"] is False


@pytest.mark.asyncio
async def test_ab_picks_winning_canvas_patch():
    """Site blocks noise_injected; real canvas should win A/B."""
    oracle = SiteOracle()
    oracle.set_rules(canvas_mode={"noise_injected", "spoofed_intel"})

    control = FingerprintProfile(canvas_mode="noise_injected", webgl_renderer="Intel Iris Xe")
    patches = PatchGenerator().generate_patches("canvas_mode")

    tester = ABTester(min_probes=40, success_threshold=0.9, concurrency=20)
    result = await tester.run_experiment(
        domain="test.com",
        control_profile=control,
        patches=patches,
        evaluator=oracle.evaluate,
        probes_per_arm=40,
    )

    assert result.control.success_rate < 0.2
    assert result.accepted is True
    assert result.winner is not None
    assert result.winner.patch_name == "canvas_use_real"
    assert result.winner.success_rate >= 0.9

    winner = tester.pick_winner_patch(result, patches)
    assert winner is not None
    assert winner.name == "canvas_use_real"


@pytest.mark.asyncio
async def test_ab_rejects_poison_patch():
    """Good control must not be replaced by a worse treatment."""
    oracle = SiteOracle()
    oracle.set_rules(canvas_mode={"noise_injected"})

    control = FingerprintProfile(canvas_mode="real")
    poison = PatchCandidate(
        name="bad_noise",
        target_vector="canvas_mode",
        description="bad",
        patch_func=lambda p: FingerprintProfile.from_dict(
            {**p.to_dict(), "canvas_mode": "noise_injected"}
        ),
        config={"canvas_mode": "noise_injected"},
    )

    tester = ABTester(min_probes=30, success_threshold=0.9)
    result = await tester.run_experiment(
        domain="test.com",
        control_profile=control,
        patches=[poison],
        evaluator=oracle.evaluate,
        probes_per_arm=30,
    )

    assert result.control.success_rate >= 0.9
    assert result.accepted is False
    assert result.winner is None


@pytest.mark.asyncio
async def test_patch_engine_ab_test_and_select():
    oracle = SiteOracle()
    oracle.set_rules(webgl_renderer={"FakeGPU"})

    control = FingerprintProfile(webgl_renderer="FakeGPU", canvas_mode="real")
    engine = PatchEngine()
    winner = await engine.ab_test_and_select(
        domain="shop.test",
        control_profile=control,
        target_vector="webgl_renderer",
        evaluator=oracle.async_evaluate,
        probes_per_arm=25,
    )
    assert winner is not None
    assert winner.success_rate >= 0.9
    assert "FakeGPU" not in str(winner.config.get("webgl_renderer", ""))


@pytest.mark.asyncio
async def test_validate_with_ab_via_validator():
    oracle = SiteOracle()
    oracle.set_rules(canvas_mode={"noise_injected"})
    control = FingerprintProfile(canvas_mode="noise_injected")
    patches = PatchGenerator().generate_patches("canvas_mode")

    engine = PatchEngine()
    winner = await engine.validator.validate_with_ab(
        patches=patches,
        domain="x.com",
        control_profile=control,
        evaluator=oracle.evaluate,
        probes_per_arm=20,
    )
    assert winner is not None
    assert engine.validator.last_experiment is not None
    assert engine.validator.last_experiment.accepted is True
