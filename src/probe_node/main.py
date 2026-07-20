"""
Probe node entry point. Connects to controller, pulls jobs, executes probes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from typing import Optional

from src.probe_node.probe import ProbeExecutor
from src.shared.models import FingerprintProfile
from src.shared.utils import normalize_domain, setup_logging

logger = setup_logging(os.getenv("LOG_LEVEL", "INFO"))


class ProbeNode:
    """
    Standalone worker that:
    1. Registers with controller / Redis
    2. Pulls probe jobs from Redis
    3. Executes probes with varied fingerprints
    4. Pushes results back
    """

    def __init__(
        self,
        node_id: Optional[str] = None,
        controller_url: Optional[str] = None,
        redis_url: Optional[str] = None,
    ):
        self.node_id = node_id or os.getenv("NODE_ID") or f"probe-{os.urandom(4).hex()}"
        self.controller_url = controller_url or os.getenv(
            "CONTROLLER_URL", "http://localhost:8000"
        )
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.redis = None
        self.playwright = None
        self.executor: Optional[ProbeExecutor] = None
        self.running = False

    async def run(self):
        from playwright.async_api import async_playwright
        from redis import asyncio as aioredis

        self.running = True
        self.playwright = await async_playwright().start()
        self.executor = ProbeExecutor(self.playwright)

        self.redis = aioredis.from_url(
            self.redis_url, encoding="utf-8", decode_responses=True
        )
        await self.redis.ping()
        await self._register()

        logger.info("Probe node %s started. Waiting for jobs...", self.node_id)

        while self.running:
            try:
                job = await self._get_job()
                if job:
                    result = await self._execute_probe(job)
                    await self._push_result(result)
                else:
                    await asyncio.sleep(1)
                    # Heartbeat
                    await self.redis.hset(
                        f"probe_nodes:{self.node_id}",
                        mapping={"last_heartbeat": datetime.utcnow().isoformat()},
                    )
            except asyncio.CancelledError:
                self.running = False
                raise
            except Exception as e:
                logger.exception("Probe error: %s", e)
                await asyncio.sleep(5)

        await self._cleanup()

    async def _register(self):
        await self.redis.hset(
            f"probe_nodes:{self.node_id}",
            mapping={
                "status": "online",
                "started_at": datetime.utcnow().isoformat(),
                "last_heartbeat": datetime.utcnow().isoformat(),
                "capabilities": json.dumps(["playwright", "chromium", "firefox"]),
                "controller_url": self.controller_url,
            },
        )
        # Expire stale keys if node dies without cleanup (refreshed via heartbeat path)
        await self.redis.expire(f"probe_nodes:{self.node_id}", 3600)

    async def _get_job(self) -> Optional[dict]:
        result = await self.redis.brpop("probe_jobs", timeout=5)
        if result:
            _, data = result
            return json.loads(data)
        return None

    async def _execute_probe(self, job: dict) -> dict:
        target = job["target"]
        profile = FingerprintProfile.from_dict(job["profile"])
        domain = job.get("target_domain") or normalize_domain(target)

        assert self.executor is not None
        result = await self.executor.execute(
            target=target, profile=profile, job_id=job.get("job_id", "")
        )

        return {
            "job_id": job.get("job_id", "unknown"),
            "node_id": self.node_id,
            "target": target,
            "target_domain": domain,
            "profile": profile.to_dict(),
            "success": result.success,
            "response_type": result.response_type,
            "challenge_type": result.challenge_type,
            "latency_ms": result.latency_ms,
            "consistency_score": result.fingerprint_consistency_score,
            "executed_at": datetime.utcnow().isoformat(),
        }

    async def _push_result(self, result: dict):
        await self.redis.lpush("probe_results", json.dumps(result))
        logger.info(
            "Result job=%s domain=%s success=%s type=%s",
            result.get("job_id"),
            result.get("target_domain"),
            result.get("success"),
            result.get("response_type"),
        )

    async def _cleanup(self):
        try:
            if self.redis:
                await self.redis.hset(
                    f"probe_nodes:{self.node_id}", mapping={"status": "offline"}
                )
                await self.redis.aclose()
        except Exception:
            pass
        try:
            if self.playwright:
                await self.playwright.stop()
        except Exception:
            pass


def main():
    node = ProbeNode()
    asyncio.run(node.run())


if __name__ == "__main__":
    main()
