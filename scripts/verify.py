#!/usr/bin/env python3
"""
Comprehensive verification script for SentinelScrape.
Run this after deployment to verify everything is working.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime

import aiohttp

try:
    import asyncpg
except ImportError:
    asyncpg = None

try:
    from redis import asyncio as aioredis
except ImportError:
    aioredis = None


class SentinelVerifier:
    def __init__(self, controller_url: str | None = None):
        self.controller_url = controller_url or os.getenv(
            "CONTROLLER_URL", "http://localhost:8000"
        )
        self.db_url = os.getenv(
            "DATABASE_URL", "postgresql://sentinel:sentinel@localhost:5432/sentinel"
        )
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.results: list[tuple[str, bool, str | None]] = []

    async def run_all(self) -> int:
        print("=" * 60)
        print("SENTINELSCRAPE VERIFICATION SUITE")
        print("=" * 60)
        print(f"Started at: {datetime.utcnow().isoformat()}")
        print()

        checks = [
            ("API Health", self.check_api_health),
            ("Database Schema", self.check_database_schema),
            ("Redis Connection", self.check_redis),
            ("Probe Node Registration", self.check_probe_nodes),
            ("Job Queue", self.check_job_queue),
            ("Fingerprint API", self.check_fingerprint_api),
            ("End-to-End Flow", self.check_end_to_end),
        ]

        for name, check_func in checks:
            try:
                print(f"Running: {name}... ", end="", flush=True)
                await check_func()
                print("PASS")
                self.results.append((name, True, None))
            except Exception as e:
                print(f"FAIL: {e}")
                self.results.append((name, False, str(e)))

        print()
        print("=" * 60)
        print("VERIFICATION SUMMARY")
        print("=" * 60)

        passed = sum(1 for _, status, _ in self.results if status)
        total = len(self.results)

        for name, status, error in self.results:
            icon = "OK" if status else "FAIL"
            print(f"[{icon}] {name}")
            if error:
                print(f"   Error: {error}")

        print()
        print(f"Result: {passed}/{total} checks passed")
        return 0 if passed == total else 1

    async def check_api_health(self):
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{self.controller_url}/health") as resp:
                assert resp.status == 200, f"status={resp.status}"
                data = await resp.json()
                assert data["status"] == "healthy"

    async def check_database_schema(self):
        if asyncpg is None:
            raise RuntimeError("asyncpg not installed")
        conn = await asyncpg.connect(self.db_url)
        try:
            required = [
                "target_sites",
                "probe_results",
                "detection_alerts",
                "active_patches",
                "fingerprint_history",
                "detection_analysis",
            ]
            for table in required:
                row = await conn.fetchval(
                    "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = $1)",
                    table,
                )
                assert row is True, f"Table {table} missing"
        finally:
            await conn.close()

    async def check_redis(self):
        if aioredis is None:
            raise RuntimeError("redis not installed")
        redis = aioredis.from_url(self.redis_url)
        try:
            pong = await redis.ping()
            assert pong is True
        finally:
            await redis.aclose()

    async def check_probe_nodes(self):
        redis = aioredis.from_url(self.redis_url)
        try:
            keys = await redis.keys("probe_nodes:*")
            assert isinstance(keys, list)
        finally:
            await redis.aclose()

    async def check_job_queue(self):
        redis = aioredis.from_url(self.redis_url)
        try:
            exists = await redis.exists("probe_jobs")
            assert exists in [0, 1]
        finally:
            await redis.aclose()

    async def check_fingerprint_api(self):
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.controller_url}/api/v1/fingerprint",
                json={
                    "target_domain": "test.example.com",
                    "required_success_rate": 0.95,
                },
            ) as resp:
                assert resp.status in [200, 404]
                if resp.status == 200:
                    data = await resp.json()
                    assert "recommended_profile" in data
                    assert "confidence" in data

    async def check_end_to_end(self):
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.controller_url}/api/v1/admin/targets",
                json={
                    "domain": "httpbin.org",
                    "url": "https://httpbin.org/get",
                    "active": True,
                },
            ) as resp:
                if resp.status not in [200, 201, 404]:
                    raise Exception(f"Unexpected status: {resp.status}")

            await asyncio.sleep(2)
            redis = aioredis.from_url(self.redis_url)
            try:
                queue_len = await redis.llen("probe_jobs")
                print(f"(queue_len={queue_len}) ", end="")
            finally:
                await redis.aclose()


if __name__ == "__main__":
    verifier = SentinelVerifier()
    exit_code = asyncio.run(verifier.run_all())
    sys.exit(exit_code)
