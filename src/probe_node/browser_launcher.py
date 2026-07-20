"""Playwright browser launcher with fingerprint profile support."""

from __future__ import annotations

import logging
from typing import Any, Optional

from src.probe_node.fingerprint_profiles import injection_scripts
from src.shared.models import FingerprintProfile

logger = logging.getLogger(__name__)


class BrowserLauncher:
    """Launch Playwright browsers configured for a FingerprintProfile."""

    def __init__(self, playwright: Any):
        self.playwright = playwright

    async def launch(self, profile: FingerprintProfile):
        engine = (profile.browser_engine or "chromium").lower()
        headless = True

        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ]

        if engine in ("firefox", "camoufox"):
            browser = await self.playwright.firefox.launch(
                headless=headless,
            )
        elif engine == "webkit":
            browser = await self.playwright.webkit.launch(headless=headless)
        else:
            browser = await self.playwright.chromium.launch(
                headless=headless,
                args=launch_args,
            )
        return browser

    async def new_context(self, browser, profile: FingerprintProfile):
        viewport = profile.viewport
        if isinstance(viewport, list):
            viewport = tuple(viewport)

        context = await browser.new_context(
            viewport={"width": int(viewport[0]), "height": int(viewport[1])},
            user_agent=profile.user_agent,
            locale=profile.language,
            timezone_id=profile.timezone,
            java_script_enabled=True,
            ignore_https_errors=True,
        )

        for script in injection_scripts(profile):
            await context.add_init_script(script)

        return context

    async def launch_with_context(self, profile: FingerprintProfile):
        browser = await self.launch(profile)
        context = await self.new_context(browser, profile)
        return browser, context
