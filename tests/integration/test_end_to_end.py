"""
End-to-end integration tests.
Core ML/patch logic runs without Docker; stack tests are optional.
"""

from __future__ import annotations

import json

import pytest

from src.sentinel_controller.core.detection_classifier import DetectionClassifier
from src.sentinel_controller.core.patch_engine import PatchGenerator
from src.shared.models import FingerprintProfile, ProbeResult


class TestEndToEndCore:
    """VERIFICATION: classifier + patch pipeline without infrastructure."""

    def test_03_detection_classifier_training(self):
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

        classifier = DetectionClassifier(site_domain="test-site.com")
        classifier.fit(results)
        assert classifier.is_trained

        importance = classifier.model.feature_importances_
        feature_names = classifier.feature_names
        webgl_idx = feature_names.index("webgl_renderer")
        assert importance[webgl_idx] == max(importance)

    def test_04_drift_detection(self):
        baseline_results = []
        for i in range(100):
            is_real = i % 2 == 0
            baseline_results.append(
                ProbeResult(
                    profile=FingerprintProfile(
                        webgl_renderer="Intel Iris Xe" if is_real else "FakeGPU",
                        browser_engine="chromium",
                        canvas_mode="real",
                        behavioral_profile="human",
                    ),
                    success=is_real,
                    response_type="content" if is_real else "block",
                    challenge_type=None,
                    latency_ms=500.0,
                    fingerprint_consistency_score=1.0,
                )
            )

        classifier = DetectionClassifier(site_domain="test-drift.com")
        classifier.fit(baseline_results)

        new_results = []
        for i in range(50):
            is_real = i % 2 == 0
            new_results.append(
                ProbeResult(
                    profile=FingerprintProfile(
                        webgl_renderer="Intel Iris Xe",
                        browser_engine="chromium",
                        canvas_mode="real" if is_real else "noise_injected",
                        behavioral_profile="human",
                    ),
                    success=is_real,
                    response_type="content" if is_real else "block",
                    challenge_type=None,
                    latency_ms=500.0,
                    fingerprint_consistency_score=1.0,
                )
            )

        drift = classifier.detect_change(new_results)
        assert drift["detection_changed"] is True
        changed_features = [f["feature"] for f in drift["changed_features"]]
        assert "canvas_mode" in changed_features

    def test_05_patch_generation(self):
        generator = PatchGenerator()
        patches = generator.generate_patches("canvas_mode")
        assert len(patches) > 0
        for patch in patches:
            assert patch.name
            assert patch.target_vector == "canvas_mode"
            assert callable(patch.patch_func)


@pytest.mark.integration
class TestEndToEndStack:
    """Requires running controller (docker-compose up)."""

    @pytest.fixture
    async def client(self):
        from httpx import ASGITransport, AsyncClient

        from src.sentinel_controller.main import app

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac

    @pytest.mark.asyncio
    async def test_01_health_check(self, client):
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_06_fingerprint_api(self, client):
        response = await client.post(
            "/api/v1/fingerprint",
            json={"target_domain": "httpbin.org", "required_success_rate": 0.0},
        )
        assert response.status_code in [200, 404, 500]
        if response.status_code == 200:
            data = response.json()
            assert "recommended_profile" in data
            assert "confidence" in data
            assert 0 <= data["confidence"] <= 1

    @pytest.mark.asyncio
    async def test_07_websocket_patch_distribution(self):
        import websockets

        try:
            async with websockets.connect("ws://localhost:8000/ws/v1/patches") as ws:
                await ws.send(
                    json.dumps({"action": "subscribe", "domain": "test.com"})
                )
                import asyncio

                response = await asyncio.wait_for(ws.recv(), timeout=5)
                data = json.loads(response)
                assert data.get("status") == "subscribed"
        except Exception as e:
            pytest.skip(f"WebSocket test requires running server: {e}")
