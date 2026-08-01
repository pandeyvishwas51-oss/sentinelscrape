"""
Background service that continuously dispatches probes to target sites.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from src.sentinel_controller.config import settings
from src.sentinel_controller.core.detection_classifier import DetectionClassifier
from src.sentinel_controller.core.patch_engine import PatchEngine, PatchValidator
from src.sentinel_controller.db import postgres as db
from src.sentinel_controller.db import redis_client
from src.shared.models import FingerprintProfile, ProbeResult
from src.shared.url_safety import UnsafeProbeURLError, validate_probe_url
from src.shared.utils import ensure_url, normalize_domain, utcnow_naive

logger = logging.getLogger(__name__)


class ProbeScheduler:
    """
    Manages the probe fleet. Continuously:
    1. Selects target sites to probe
    2. Generates fingerprint variation matrices
    3. Dispatches probe jobs to available nodes
    4. Collects results and triggers detection analysis
    """

    def __init__(self):
        self.redis = None
        self.classifiers: Dict[str, DetectionClassifier] = {}
        self.patch_engine = PatchEngine()
        self.patch_validator = PatchValidator()
        self.running = False
        self._tick_count = 0

    async def run(self):
        """Main loop. Runs forever until cancelled."""
        try:
            self.redis = await redis_client.get_redis()
        except Exception as e:
            logger.error("Probe scheduler could not connect to Redis: %s", e)
            # Retry loop will handle re-init
            self.redis = None

        self.running = True
        logger.info("ProbeScheduler started")

        while self.running:
            try:
                if self.redis is None:
                    self.redis = await redis_client.get_redis()
                await self._tick()
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                self.running = False
                raise
            except Exception as e:
                logger.exception("Probe scheduler error: %s", e)
                await asyncio.sleep(30)

    async def stop(self):
        self.running = False

    async def _tick(self):
        self._tick_count += 1
        targets = await self._get_active_targets()

        for target in targets:
            last_probe = await self._get_last_probe_time(target["domain"])
            interval = timedelta(minutes=target.get("probe_interval_minutes", 5))
            if datetime.utcnow() - last_probe > interval:
                await self._dispatch_probes(target)

        await self._process_results()
        # Run analysis every few ticks to avoid thrashing
        if self._tick_count % 3 == 0:
            await self._run_detection_analysis()

    async def _get_active_targets(self) -> List[dict]:
        try:
            rows = await db.fetch(
                """
                SELECT domain, url, probe_interval_minutes
                FROM target_sites
                WHERE active = true
                """
            )
            if rows:
                return [
                    {
                        "domain": r["domain"],
                        "url": r["url"],
                        "probe_interval_minutes": r["probe_interval_minutes"] or 5,
                    }
                    for r in rows
                ]
        except Exception as e:
            logger.warning("Failed to load targets from DB: %s", e)

        # MVP fallback
        return [
            {
                "domain": "httpbin.org",
                "url": "https://httpbin.org/get",
                "probe_interval_minutes": 5,
            }
        ]

    async def _get_last_probe_time(self, domain: str) -> datetime:
        try:
            raw = await self.redis.get(f"{redis_client.LAST_PROBE_PREFIX}{domain}")
            if raw:
                return datetime.fromisoformat(raw)
        except Exception:
            pass
        return datetime.utcnow() - timedelta(days=1)

    async def _dispatch_probes(self, target: dict):
        domain = target["domain"]
        url = ensure_url(target.get("url") or domain)
        try:
            validate_probe_url(
                url,
                resolve_dns=settings.PROBE_URL_RESOLVE_DNS,
                # Scheduler should not enqueue jobs we already know are unsafe.
                # If DNS is temporarily down, skip this tick rather than enqueue
                # a URL the probe node will reject (or worse, hit after rebinding).
                allow_unresolved=False,
            )
        except UnsafeProbeURLError as e:
            logger.error(
                "Skipping probe dispatch for %s — unsafe/unresolved URL %s: %s",
                domain,
                url,
                e,
            )
            return

        profiles = self._generate_variation_matrix(domain)

        for profile in profiles:
            job = {
                "job_id": f"{domain}_{datetime.utcnow().isoformat()}_{random.randint(1000, 9999)}",
                "target": url,
                "target_domain": domain,
                "profile": profile.to_dict(),
                "priority": "normal",
                "created_at": datetime.utcnow().isoformat(),
            }
            await redis_client.enqueue_probe_job(job)

        await self.redis.set(
            f"{redis_client.LAST_PROBE_PREFIX}{domain}",
            datetime.utcnow().isoformat(),
        )
        logger.info("Dispatched %d probes for %s", len(profiles), domain)

    def _generate_variation_matrix(self, target: str) -> List[FingerprintProfile]:
        """
        Generate a systematic set of fingerprint profiles to test.
        Full factorial is huge; MVP uses a curated orthogonal subset.
        """
        tls_options = ["chrome_126", "python_requests", "curl"]
        browser_options = ["chromium", "firefox"]
        canvas_options = ["real", "spoofed_intel", "noise_injected"]
        behavioral_options = ["human", "instant", "jittered"]

        # Curated matrix (covers main axes without 3*2*3*3 = 54 jobs)
        curated = [
            ("chrome_126", "chromium", "real", "human"),
            ("chrome_126", "chromium", "spoofed_intel", "human"),
            ("chrome_126", "chromium", "noise_injected", "human"),
            ("chrome_126", "firefox", "real", "human"),
            ("python_requests", "chromium", "real", "instant"),
            ("curl", "chromium", "real", "instant"),
            ("chrome_126", "chromium", "real", "jittered"),
            ("chrome_126", "chromium", "real", "instant"),
            ("chrome_126", "firefox", "spoofed_intel", "jittered"),
            ("python_requests", "firefox", "noise_injected", "human"),
            ("chrome_126", "chromium", "spoofed_intel", "instant"),
            ("chrome_126", "firefox", "noise_injected", "instant"),
        ]

        profiles: List[FingerprintProfile] = []
        for tls, browser, canvas, behavior in curated[: settings.PROBE_MATRIX_MAX_PROFILES]:
            profiles.append(
                FingerprintProfile(
                    tls_stack=tls,
                    browser_engine=browser,
                    canvas_mode=canvas,
                    behavioral_profile=behavior,
                    http2_settings="chrome" if "chrome" in tls else "firefox",
                    webgl_renderer="Intel Iris Xe" if canvas == "real" else "FakeGPU",
                )
            )

        # Optional full factorial if explicitly expanded later
        _ = (tls_options, browser_options, canvas_options, behavioral_options, target)
        return profiles

    async def _process_results(self):
        """Pull completed probe results from Redis and store in DB."""
        try:
            results = await redis_client.pop_probe_results(max_items=50, timeout=0)
        except Exception as e:
            logger.warning("Failed to pop probe results: %s", e)
            return

        for result_data in results:
            try:
                domain = normalize_domain(
                    result_data.get("target_domain")
                    or result_data.get("target", "unknown")
                )
                profile = result_data.get("profile", {})
                if isinstance(profile, str):
                    profile = json.loads(profile)

                await db.execute(
                    """
                    INSERT INTO probe_results
                    (job_id, target_domain, profile, success, response_type,
                     challenge_type, latency_ms, consistency_score, node_id, created_at)
                    VALUES ($1, $2, $3::jsonb, $4, $5, $6, $7, $8, $9, $10)
                    """,
                    result_data.get("job_id", "unknown"),
                    domain,
                    json.dumps(profile),
                    bool(result_data.get("success", False)),
                    result_data.get("response_type", "error"),
                    result_data.get("challenge_type"),
                    float(result_data.get("latency_ms", 0.0)),
                    float(result_data.get("consistency_score", 0.0)),
                    result_data.get("node_id"),
                    utcnow_naive(),
                )
            except Exception as e:
                logger.exception("Failed to store probe result: %s", e)

    async def _run_detection_analysis(self):
        try:
            rows = await db.fetch(
                """
                SELECT pr.target_domain, COUNT(*) as new_count
                FROM probe_results pr
                LEFT JOIN detection_analysis da
                  ON da.target_domain = pr.target_domain
                WHERE pr.created_at > COALESCE(da.last_analysis_at, '1970-01-01')
                GROUP BY pr.target_domain
                HAVING COUNT(*) >= $1
                """,
                settings.CLASSIFIER_MIN_SAMPLES,
            )
        except Exception as e:
            logger.debug("Detection analysis query failed: %s", e)
            return

        for row in rows:
            await self._analyze_domain(row["target_domain"])

    async def _analyze_domain(self, domain: str):
        if domain not in self.classifiers:
            self.classifiers[domain] = DetectionClassifier(site_domain=domain)

        classifier = self.classifiers[domain]

        try:
            rows = await db.fetch(
                """
                SELECT profile, success, response_type, challenge_type,
                       latency_ms, consistency_score
                FROM probe_results
                WHERE target_domain = $1
                ORDER BY created_at DESC
                LIMIT 500
                """,
                domain,
            )
        except Exception as e:
            logger.warning("Could not load probe results for %s: %s", domain, e)
            return

        results: List[ProbeResult] = []
        for row in rows:
            profile_data = row["profile"]
            if isinstance(profile_data, str):
                profile_data = json.loads(profile_data)
            results.append(
                ProbeResult(
                    profile=FingerprintProfile.from_dict(profile_data),
                    success=row["success"],
                    response_type=row["response_type"],
                    challenge_type=row["challenge_type"],
                    latency_ms=float(row["latency_ms"]),
                    fingerprint_consistency_score=float(row["consistency_score"] or 0.0),
                )
            )

        if len(results) < settings.CLASSIFIER_MIN_SAMPLES:
            return

        if not classifier.is_trained:
            classifier.fit(results)
            await self._save_classifier(domain, classifier)
        else:
            drift_report = classifier.detect_change(results[:50])
            if drift_report.get("detection_changed"):
                await self._handle_detection_change(domain, drift_report)
            classifier.fit(results)

        # Update analysis timestamp
        await db.execute(
            """
            INSERT INTO detection_analysis (target_domain, last_analysis_at, model_version, updated_at)
            VALUES ($1, $2, $3, $2)
            ON CONFLICT (target_domain) DO UPDATE SET
                last_analysis_at = EXCLUDED.last_analysis_at,
                model_version = EXCLUDED.model_version,
                updated_at = EXCLUDED.updated_at
            """,
            domain,
            utcnow_naive(),
            "rf-v1",
        )

        # Promote best successful profile to fingerprint history
        await self._promote_best_profile(domain, results)

    async def _promote_best_profile(self, domain: str, results: List[ProbeResult]):
        successes = [r for r in results if r.success]
        if not successes:
            return
        # Pick most common successful profile signature
        best = successes[0]
        success_rate = len(successes) / max(len(results), 1)
        try:
            from src.sentinel_controller.core.fingerprint_store import FingerprintStore

            store = FingerprintStore()
            await store.upsert_fingerprint(
                domain=domain,
                profile=best.profile.to_dict(),
                success_rate=success_rate,
                activate=True,
            )
        except Exception as e:
            logger.debug("Could not promote fingerprint for %s: %s", domain, e)

    async def _handle_detection_change(self, domain: str, drift_report: dict):
        logger.warning(
            "DETECTION CHANGE: %s features=%s action=%s",
            domain,
            drift_report.get("changed_features"),
            drift_report.get("recommended_action"),
        )

        await db.execute(
            """
            INSERT INTO detection_alerts
            (target_domain, changed_features, confidence, recommended_action, created_at)
            VALUES ($1, $2::jsonb, $3, $4, $5)
            """,
            domain,
            json.dumps(drift_report.get("changed_features", [])),
            float(drift_report.get("confidence", 0.0)),
            drift_report.get("recommended_action"),
            utcnow_naive(),
        )

        # Build a control profile from the best known fingerprint (or defaults)
        control_profile = await self._control_profile_for(domain)

        for feature in drift_report.get("changed_features", []):
            fname = feature.get("feature") if isinstance(feature, dict) else str(feature)
            patches = self.patch_engine.generate_patches(fname)
            if not patches:
                continue

            # Prefer multi-arm A/B using empirical rates from recent probes.
            # Falls back to per-patch dry-run if not enough history.
            evaluator = await self._build_historical_evaluator(domain, fname)
            if evaluator is not None:
                validated = await self.patch_validator.validate_with_ab(
                    patches=patches,
                    domain=domain,
                    control_profile=control_profile,
                    evaluator=evaluator,
                    probes_per_arm=settings.PATCH_MIN_PROBES,
                )
                if validated and validated.success_rate >= settings.PATCH_SUCCESS_THRESHOLD:
                    await self._deploy_patch(domain, validated)
                    break
            else:
                for patch in patches:
                    validated = await self.patch_validator.validate_patch(patch, domain)
                    if validated and validated.success_rate >= settings.PATCH_SUCCESS_THRESHOLD:
                        await self._deploy_patch(domain, validated)
                        break

    async def _control_profile_for(self, domain: str) -> FingerprintProfile:
        """Best known profile for domain, used as A/B control arm."""
        try:
            from src.sentinel_controller.core.fingerprint_store import FingerprintStore

            store = FingerprintStore()
            fp = await store.get_fingerprint(domain=domain, min_success_rate=0.0)
            if fp and fp.get("recommended_profile"):
                return FingerprintProfile.from_dict(fp["recommended_profile"])
        except Exception as e:
            logger.debug("control profile fallback for %s: %s", domain, e)
        return FingerprintProfile()

    async def _build_historical_evaluator(self, domain: str, vector: str):
        """Async version: query DB for empirical success by feature value."""
        try:
            rows = await db.fetch(
                """
                SELECT profile, success
                FROM probe_results
                WHERE target_domain = $1
                ORDER BY created_at DESC
                LIMIT 500
                """,
                domain,
            )
        except Exception:
            return None

        if len(rows) < 20:
            return None

        # Empirical P(success | feature=value)
        from collections import defaultdict

        counts: dict = defaultdict(lambda: [0, 0])  # value -> [successes, trials]
        for row in rows:
            profile = row["profile"]
            if isinstance(profile, str):
                profile = json.loads(profile)
            value = str(profile.get(vector, "__missing__"))
            counts[value][1] += 1
            if row["success"]:
                counts[value][0] += 1

        rates = {
            v: (s / t if t else 0.0)
            for v, (s, t) in counts.items()
        }
        if not rates:
            return None

        def evaluator(profile: FingerprintProfile) -> bool:
            import random as _random

            value = str(getattr(profile, vector, "__missing__"))
            # If value unseen, use global mean
            if value in rates:
                p = rates[value]
            else:
                p = sum(rates.values()) / len(rates)
            return _random.random() < p

        return evaluator

    async def _deploy_patch(self, domain: str, patch):
        config = dict(patch.config)
        config["patch_func"] = getattr(patch.patch_func, "__name__", "unknown")

        await db.execute(
            """
            INSERT INTO active_patches
            (target_domain, patch_name, patch_config, success_rate, validated_at, updated_at)
            VALUES ($1, $2, $3::jsonb, $4, $5, $5)
            ON CONFLICT (target_domain) DO UPDATE SET
                patch_name = EXCLUDED.patch_name,
                patch_config = EXCLUDED.patch_config,
                success_rate = EXCLUDED.success_rate,
                validated_at = EXCLUDED.validated_at,
                updated_at = EXCLUDED.updated_at
            """,
            domain,
            patch.name,
            json.dumps(config),
            float(patch.success_rate),
            utcnow_naive(),
        )

        await redis_client.publish(
            f"patches:{domain}",
            {
                "domain": domain,
                "patch": patch.name,
                "config": config,
                "success_rate": patch.success_rate,
                "deployed_at": datetime.utcnow().isoformat(),
            },
        )
        # Also publish to global channel for WebSocket hub
        await redis_client.publish(
            "patches:all",
            {
                "domain": domain,
                "patch": patch.name,
                "config": config,
                "success_rate": patch.success_rate,
                "deployed_at": datetime.utcnow().isoformat(),
            },
        )
        logger.info("Deployed patch %s for %s", patch.name, domain)

    async def _save_classifier(self, domain: str, classifier: DetectionClassifier):
        import os

        import joblib

        os.makedirs(settings.CLASSIFIER_MODEL_PATH, exist_ok=True)
        # Sanitize domain for filesystem
        safe = domain.replace("/", "_").replace(":", "_")
        path = os.path.join(settings.CLASSIFIER_MODEL_PATH, f"{safe}.joblib")
        try:
            joblib.dump(classifier, path)
        except Exception as e:
            logger.warning("Could not save classifier for %s: %s", domain, e)
