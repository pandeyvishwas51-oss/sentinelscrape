"""
SDK for scrapers to pull fingerprints and receive patch updates.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

PatchCallback = Callable[[dict], Awaitable[None] | None]


class SentinelClient:
    """
    Scraper-facing client.

    Usage:
        client = SentinelClient("http://localhost:8000")
        fp = await client.get_fingerprint("example.com")
        await client.subscribe_patches(["example.com"], on_patch)
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: Optional[str] = None,
        timeout: float = 30.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._ws_task: Optional[asyncio.Task] = None

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-Sentinel-API-Key"] = self.api_key
        return headers

    async def get_fingerprint(
        self,
        domain: str,
        required_success_rate: float = 0.95,
        preferred_browser: Optional[str] = None,
    ) -> dict:
        payload = {
            "target_domain": domain,
            "required_success_rate": required_success_rate,
        }
        if preferred_browser:
            payload["preferred_browser"] = preferred_browser

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/api/v1/fingerprint",
                json=payload,
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_fingerprint_batch(self, domains: List[str]) -> List[dict]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/api/v1/fingerprint/batch",
                json={"domains": domains},
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_active_patch(self, domain: str) -> Optional[dict]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{self.base_url}/api/v1/patches/{domain}",
                headers=self._headers(),
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()

    async def health(self) -> dict:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{self.base_url}/health")
            resp.raise_for_status()
            return resp.json()

    def apply_profile_to_playwright_context_options(self, profile: dict) -> dict:
        """Map a recommended_profile dict to Playwright new_context kwargs."""
        viewport = profile.get("viewport") or [1920, 1080]
        if isinstance(viewport, tuple):
            viewport = list(viewport)
        return {
            "user_agent": profile.get("user_agent"),
            "viewport": {
                "width": int(viewport[0]),
                "height": int(viewport[1]),
            },
            "locale": profile.get("language", "en-US"),
            "timezone_id": profile.get("timezone", "America/New_York"),
        }

    async def subscribe_patches(
        self,
        domains: List[str],
        callback: PatchCallback,
        *,
        reconnect: bool = True,
    ) -> None:
        """
        Blocking-style async loop that receives patch events over WebSocket.
        """
        try:
            import websockets
        except ImportError as e:
            raise RuntimeError("websockets package required for subscribe_patches") from e

        ws_url = self.base_url.replace("https://", "wss://").replace("http://", "ws://")
        ws_url = f"{ws_url}/ws/v1/patches"

        while True:
            try:
                async with websockets.connect(ws_url) as ws:
                    for domain in domains:
                        await ws.send(
                            json.dumps({"action": "subscribe", "domain": domain})
                        )
                    async for message in ws:
                        data = json.loads(message)
                        if data.get("status") == "subscribed":
                            continue
                        result = callback(data)
                        if asyncio.iscoroutine(result):
                            await result
            except Exception as e:
                logger.warning("Patch WebSocket error: %s", e)
                if not reconnect:
                    raise
                await asyncio.sleep(3)
