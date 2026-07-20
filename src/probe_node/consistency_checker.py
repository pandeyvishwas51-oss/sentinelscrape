"""Cross-signal fingerprint consistency scoring."""

from __future__ import annotations

from typing import Any

from src.shared.models import FingerprintProfile


class ConsistencyChecker:
    """
    Score how coherent a live browser environment is with the intended profile.

    Returns 0.0–1.0. Low scores indicate spoofing leaks (e.g. UA says Chrome
    but WebGL/platform disagree).
    """

    async def check(self, page: Any, profile: FingerprintProfile) -> float:
        try:
            signals = await page.evaluate(
                """() => ({
                    userAgent: navigator.userAgent,
                    platform: navigator.platform,
                    languages: navigator.languages,
                    webdriver: navigator.webdriver,
                    hardwareConcurrency: navigator.hardwareConcurrency,
                    deviceMemory: navigator.deviceMemory || null,
                    cookieEnabled: navigator.cookieEnabled,
                    maxTouchPoints: navigator.maxTouchPoints || 0,
                })"""
            )
        except Exception:
            return 0.5

        score = 0.0
        checks = 0

        def match(cond: bool):
            nonlocal score, checks
            checks += 1
            if cond:
                score += 1.0

        ua = (signals.get("userAgent") or "").lower()
        expected_ua = (profile.user_agent or "").lower()
        ua_ok = bool(expected_ua) and (
            expected_ua[:40] in ua or "chrome" in ua or "firefox" in ua
        )
        match(ua_ok)

        # webdriver should be hidden when profile says so
        match(bool(signals.get("webdriver")) == bool(profile.has_webdriver))

        match(bool(signals.get("cookieEnabled")) == bool(profile.cookie_enabled))

        hc = signals.get("hardwareConcurrency")
        if hc is not None:
            match(int(hc) == int(profile.hardware_concurrency))

        platform = signals.get("platform") or ""
        if profile.platform:
            # Soft match: Win32 vs Windows
            match(
                profile.platform.lower() in platform.lower()
                or platform.lower() in profile.platform.lower()
                or ("win" in profile.platform.lower() and "win" in platform.lower())
            )

        touch = int(signals.get("maxTouchPoints") or 0) > 0
        match(touch == bool(profile.touch_support))

        if checks == 0:
            return 0.5
        return max(0.0, min(1.0, score / checks))
