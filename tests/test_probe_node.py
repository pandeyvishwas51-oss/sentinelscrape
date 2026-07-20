"""Unit tests for probe node helpers (no live browser required)."""

from __future__ import annotations

from src.probe_node.consistency_checker import ConsistencyChecker
from src.probe_node.fingerprint_profiles import default_profiles, injection_scripts
from src.probe_node.response_classifier import ResponseClassifier
from src.shared.models import FingerprintProfile


class FakeResponse:
    def __init__(self, status: int):
        self.status = status


class FakePage:
    url = "https://example.com/"


def test_response_classifier_success():
    clf = ResponseClassifier()
    profile = FingerprintProfile()
    result = clf.classify(
        FakePage(),
        FakeResponse(200),
        "<html><body>Hello world content that is long enough</body></html>",
        profile,
        latency_ms=120.0,
    )
    assert result.success is True
    assert result.response_type == "content"


def test_response_classifier_challenge():
    clf = ResponseClassifier()
    profile = FingerprintProfile()
    html = "<html>Just a moment... cf-browser-verification challenge-platform</html>"
    result = clf.classify(FakePage(), FakeResponse(403), html, profile)
    assert result.success is False
    assert result.response_type == "challenge"
    assert result.challenge_type in {"js_challenge", "turnstile"}


def test_response_classifier_block():
    clf = ResponseClassifier()
    profile = FingerprintProfile()
    result = clf.classify(
        FakePage(),
        FakeResponse(403),
        "Access Denied — bot detected",
        profile,
    )
    assert result.success is False
    assert result.response_type in {"block", "challenge"}


def test_response_classifier_rate_limit():
    clf = ResponseClassifier()
    result = clf.classify(FakePage(), FakeResponse(429), "slow down", FingerprintProfile())
    assert result.response_type == "rate_limit"
    assert result.success is False


def test_injection_scripts_include_stealth():
    profile = FingerprintProfile(has_webdriver=False, canvas_mode="noise_injected")
    scripts = injection_scripts(profile)
    assert len(scripts) >= 2
    joined = "\n".join(scripts)
    assert "webdriver" in joined.lower()


def test_default_profiles_nonempty():
    profiles = default_profiles()
    assert len(profiles) >= 1
    assert all(isinstance(p, FingerprintProfile) for p in profiles)


def test_fingerprint_profile_roundtrip():
    p = FingerprintProfile(viewport=(1280, 720), canvas_mode="spoofed_intel")
    d = p.to_dict()
    p2 = FingerprintProfile.from_dict(d)
    assert p2.viewport == (1280, 720)
    assert p2.canvas_mode == "spoofed_intel"
