#!/usr/bin/env python3
"""Seed synthetic probe results and fingerprints for local demos."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime

# Ensure project root on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncpg

from src.shared.models import FingerprintProfile

DB_URL = os.getenv(
    "DATABASE_URL", "postgresql://sentinel:sentinel@localhost:5432/sentinel"
)


async def main():
    conn = await asyncpg.connect(DB_URL)
    try:
        await conn.execute(
            """
            INSERT INTO target_sites (domain, url, active, probe_interval_minutes)
            VALUES ($1, $2, true, 5)
            ON CONFLICT (domain) DO UPDATE SET active = true, url = EXCLUDED.url
            """,
            "httpbin.org",
            "https://httpbin.org/get",
        )

        # Synthetic results: webgl is the signal
        for i in range(80):
            is_real = i % 2 == 0
            profile = FingerprintProfile(
                webgl_renderer="Intel Iris Xe" if is_real else "FakeGPU",
                browser_engine="chromium",
                canvas_mode="real",
                behavioral_profile="human",
            )
            await conn.execute(
                """
                INSERT INTO probe_results
                (job_id, target_domain, profile, success, response_type,
                 challenge_type, latency_ms, consistency_score, node_id, created_at)
                VALUES ($1, $2, $3::jsonb, $4, $5, $6, $7, $8, $9, $10)
                """,
                f"seed-{i}",
                "httpbin.org",
                json.dumps(profile.to_dict()),
                is_real,
                "content" if is_real else "block",
                None,
                400.0 + i,
                1.0 if is_real else 0.3,
                "seed-node",
                datetime.utcnow(),
            )

        good = FingerprintProfile(
            webgl_renderer="Intel Iris Xe",
            browser_engine="chromium",
            canvas_mode="real",
        )
        await conn.execute(
            """
            INSERT INTO fingerprint_history
            (target_domain, profile, success_rate, active, created_at)
            VALUES ($1, $2::jsonb, $3, true, $4)
            """,
            "httpbin.org",
            json.dumps(good.to_dict()),
            0.97,
            datetime.utcnow(),
        )
        print("Seeded httpbin.org with 80 probe results + fingerprint history")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
