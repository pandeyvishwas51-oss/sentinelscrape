"""Core probe execution logic."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from typing import Any, Optional

from src.probe_node.browser_launcher import BrowserLauncher
from src.probe_node.consistency_checker import ConsistencyChecker
from src.probe_node.response_classifier import ResponseClassifier
from src.shared.models import FingerprintProfile, ProbeResult
from src.shared.url_safety import UnsafeProbeURLError, validate_probe_url
from src.shared.utils import ensure_url

logger = logging.getLogger(__name__)


class ProbeExecutor:
    def __init__(self, playwright: Any, timeout_seconds: Optional[int] = None):
        self.playwright = playwright
        self.timeout_seconds = timeout_seconds or int(
            os.getenv("PROBE_TIMEOUT_SECONDS", "30")
        )
        self.launcher = BrowserLauncher(playwright)
        self.classifier = ResponseClassifier()
        self.consistency = ConsistencyChecker()
        # Fail closed on unresolved hosts at execution time (SSRF defense in depth)
        self.resolve_dns = os.getenv("PROBE_URL_RESOLVE_DNS", "true").lower() in (
            "1",
            "true",
            "yes",
        )

    async def execute(
        self, target: str, profile: FingerprintProfile, job_id: str = ""
    ) -> ProbeResult:
        url = ensure_url(target)
        start = datetime.utcnow()
        browser = None

        try:
            validate_probe_url(
                url,
                resolve_dns=self.resolve_dns,
                allow_unresolved=False,
            )
        except UnsafeProbeURLError as e:
            logger.warning(
                "Refusing unsafe probe target url=%s job=%s: %s", url, job_id, e
            )
            return ProbeResult(
                profile=profile,
                success=False,
                response_type="error",
                challenge_type=None,
                latency_ms=0.0,
                fingerprint_consistency_score=0.0,
            )

        try:
            browser, context = await self.launcher.launch_with_context(profile)

            if profile.behavioral_profile == "human":
                await self._inject_human_behavior(context)

            page = await context.new_page()
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self.timeout_seconds * 1000,
            )

            # Allow JS challenges a short window
            wait = 0.5 if profile.behavioral_profile == "instant" else 2.0
            await asyncio.sleep(wait)

            content = await page.content()
            latency = (datetime.utcnow() - start).total_seconds() * 1000
            result = self.classifier.classify(
                page, response, content, profile, latency_ms=latency
            )
            result.fingerprint_consistency_score = await self.consistency.check(
                page, profile
            )
            await context.close()
            return result

        except Exception as e:
            logger.warning("Probe failed for %s job=%s: %s", url, job_id, e)
            return ProbeResult(
                profile=profile,
                success=False,
                response_type="error",
                challenge_type=None,
                latency_ms=self.timeout_seconds * 1000,
                fingerprint_consistency_score=0.0,
            )
        finally:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass

    async def _inject_human_behavior(self, context):
        """Inject lightweight human-like interaction helpers."""
        await context.add_init_script(
            """
            window.__sentinelHuman = true;
            // Soften automation timing assumptions
            const originalRAF = window.requestAnimationFrame;
            window.requestAnimationFrame = function(cb) {
              return originalRAF.call(window, function(ts) {
                return cb(ts + Math.random() * 2);
              });
            };
            """
        )
