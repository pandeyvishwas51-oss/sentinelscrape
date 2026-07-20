"""Classify probe HTTP/HTML responses into success, challenge, block, etc."""

from __future__ import annotations

import re
from typing import Any, Optional

from src.shared.models import FingerprintProfile, ProbeResult

CHALLENGE_PATTERNS = [
    (re.compile(r"cf-browser-verification|challenge-platform|turnstile", re.I), "turnstile"),
    (re.compile(r"cf-challenge|just a moment|checking your browser", re.I), "js_challenge"),
    (re.compile(r"datadome|dd\.js|geo\.captcha", re.I), "datadome"),
    (re.compile(r"g-recaptcha|hcaptcha|captcha", re.I), "captcha"),
    (re.compile(r"perimeterx|_px|human challenge", re.I), "perimeterx"),
    (re.compile(r"akamai|access denied.*bot", re.I), "akamai"),
]

BLOCK_PATTERNS = [
    re.compile(r"access denied|request blocked|bot detected|unusual traffic", re.I),
    re.compile(r"error 1020|error 1015|rate limited", re.I),
]


class ResponseClassifier:
    """Map page content + status code to a ProbeResult."""

    def classify(
        self,
        page: Any,
        response: Any,
        content: str,
        profile: FingerprintProfile,
        latency_ms: float = 0.0,
    ) -> ProbeResult:
        status = getattr(response, "status", None) if response is not None else None
        url = ""
        try:
            url = page.url if page is not None else ""
        except Exception:
            url = ""

        challenge_type = self._detect_challenge(content, url)
        response_type, success = self._classify_type(status, content, challenge_type)

        return ProbeResult(
            profile=profile,
            success=success,
            response_type=response_type,
            challenge_type=challenge_type,
            latency_ms=latency_ms,
            fingerprint_consistency_score=1.0,
        )

    def _detect_challenge(self, content: str, url: str) -> Optional[str]:
        blob = f"{url}\n{content[:50000]}"
        for pattern, name in CHALLENGE_PATTERNS:
            if pattern.search(blob):
                return name
        return None

    def _classify_type(
        self, status: Optional[int], content: str, challenge_type: Optional[str]
    ) -> tuple[str, bool]:
        if challenge_type:
            return "challenge", False

        if status is not None:
            if status == 429:
                return "rate_limit", False
            if status in (403, 401, 406):
                for pat in BLOCK_PATTERNS:
                    if pat.search(content or ""):
                        return "block", False
                # Soft 403 without clear block page — still failure
                return "block", False
            if status >= 500:
                return "error", False
            if 200 <= status < 300:
                # Empty or tiny body may still be a soft block
                if content and len(content) < 50:
                    return "block", False
                return "content", True

        for pat in BLOCK_PATTERNS:
            if pat.search(content or ""):
                return "block", False

        if content and len(content) > 100:
            return "content", True

        return "error", False
