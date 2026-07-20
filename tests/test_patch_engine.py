"""Unit tests for patch generation and validation."""

from __future__ import annotations

import pytest

from src.sentinel_controller.core.patch_engine import (
    PatchEngine,
    PatchGenerator,
    PatchValidator,
)
from src.shared.models import FingerprintProfile


def test_generate_canvas_patches():
    generator = PatchGenerator()
    patches = generator.generate_patches("canvas_mode")
    assert len(patches) > 0
    for patch in patches:
        assert patch.name
        assert patch.target_vector == "canvas_mode"
        assert callable(patch.patch_func)


def test_patch_applies_to_profile():
    generator = PatchGenerator()
    patches = generator.generate_patches("canvas_mode")
    profile = FingerprintProfile(canvas_mode="noise_injected")
    patched = patches[0].apply(profile)
    assert isinstance(patched, FingerprintProfile)
    assert patched.canvas_mode in {"real", "spoofed_intel", "noise_injected"}


def test_patch_engine_facade():
    engine = PatchEngine()
    patches = engine.generate_patches("webgl_renderer")
    assert any("webgl" in p.name for p in patches)


@pytest.mark.asyncio
async def test_patch_validator_accepts_high_rate():
    generator = PatchGenerator()
    patch = generator.generate_patches("canvas_mode")[0]
    validator = PatchValidator()
    validated = await validator.validate_patch(
        patch, "example.com", simulated_success_rate=0.95
    )
    assert validated is not None
    assert validated.validated is True
    assert validated.success_rate == 0.95


@pytest.mark.asyncio
async def test_patch_validator_rejects_low_rate():
    generator = PatchGenerator()
    patch = generator.generate_patches("canvas_mode")[0]
    validator = PatchValidator()
    validated = await validator.validate_patch(
        patch, "example.com", simulated_success_rate=0.1
    )
    assert validated is None


def test_unknown_vector_fallback():
    generator = PatchGenerator()
    patches = generator.generate_patches("totally_unknown_vector")
    assert len(patches) == 1
    assert "manual" in patches[0].description.lower() or "generic" in patches[0].name
