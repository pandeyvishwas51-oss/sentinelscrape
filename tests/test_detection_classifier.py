"""Unit tests for DetectionClassifier."""

from __future__ import annotations

from src.sentinel_controller.core.detection_classifier import DetectionClassifier
from src.shared.models import FingerprintProfile, ProbeResult


def test_fit_and_feature_importance(synthetic_results):
    classifier = DetectionClassifier(site_domain="test-site.com")
    classifier.fit(synthetic_results)

    assert classifier.is_trained
    importance = classifier.model.feature_importances_
    feature_names = classifier.feature_names

    webgl_idx = feature_names.index("webgl_renderer")
    webgl_importance = importance[webgl_idx]
    assert webgl_importance == max(importance)


def test_predict_proba(synthetic_results):
    classifier = DetectionClassifier(site_domain="test-site.com")
    classifier.fit(synthetic_results)

    good = FingerprintProfile(webgl_renderer="Intel Iris Xe", canvas_mode="real")
    bad = FingerprintProfile(webgl_renderer="FakeGPU", canvas_mode="real")

    p_good = classifier.predict_proba(good)
    p_bad = classifier.predict_proba(bad)
    assert p_good > p_bad


def test_drift_detection():
    baseline = []
    for i in range(100):
        is_real = i % 2 == 0
        baseline.append(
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

    classifier = DetectionClassifier(site_domain="test-drift.com", drift_threshold=0.2)
    classifier.fit(baseline)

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


def test_insufficient_samples_no_crash():
    classifier = DetectionClassifier(site_domain="tiny.com")
    classifier.fit([])
    assert classifier.is_trained is False
