#!/usr/bin/env python3
"""
SentinelScrape — Full A/B testing demo (no Docker required).

Simulates a protected e-commerce site whose bot-detection rules CHANGE,
then walks through the exact control loop this repo automates:

  1. Probe with fingerprint variants
  2. Train a detection classifier (which signal is blocking us?)
  3. Detect drift when the site's rules change
  4. Generate candidate patches
  5. A/B test patches (control vs treatments)
  6. Deploy the winner and show the scraper-facing fingerprint API shape

Run:
  source .venv/bin/activate
  python scripts/demo_ab_test.py
"""

from __future__ import annotations

import asyncio
import random
import sys
import os
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.sentinel_controller.core.ab_tester import ABTester, SiteOracle
from src.sentinel_controller.core.detection_classifier import DetectionClassifier
from src.sentinel_controller.core.patch_engine import PatchEngine, PatchGenerator
from src.shared.models import FingerprintProfile, ProbeResult

# ---------------------------------------------------------------------------
# Pretty printing
# ---------------------------------------------------------------------------

W = 72


def banner(title: str):
    print()
    print("=" * W)
    print(f"  {title}")
    print("=" * W)


def step(n: int, title: str):
    print()
    print(f"── STEP {n}: {title}")
    print("-" * W)


def bar(rate: float, width: int = 30) -> str:
    filled = int(round(rate * width))
    return "█" * filled + "░" * (width - filled)


def print_arm(label: str, rate: float, trials: int, successes: int, mark: str = " "):
    print(
        f"  {mark} {label:<28} {bar(rate)}  {rate:6.1%}  "
        f"({successes}/{trials})"
    )


# ---------------------------------------------------------------------------
# Synthetic probe generation under a SiteOracle
# ---------------------------------------------------------------------------

def generate_matrix_probes(oracle: SiteOracle, n: int = 100) -> list[ProbeResult]:
    """Full factorial-ish probes so the RF can learn the blocking signal."""
    results = []
    canvas_opts = ["real", "spoofed_intel", "noise_injected"]
    webgl_opts = ["Intel Iris Xe", "FakeGPU", "NVIDIA GeForce RTX 3060"]
    behavior_opts = ["human", "instant", "jittered"]

    for i in range(n):
        profile = FingerprintProfile(
            canvas_mode=canvas_opts[i % len(canvas_opts)],
            webgl_renderer=webgl_opts[i % len(webgl_opts)],
            behavioral_profile=behavior_opts[i % len(behavior_opts)],
            browser_engine="chromium",
            tls_stack="chrome_126",
        )
        # Add some pure signal samples so importance is clear
        if i < 40:
            if i % 2 == 0:
                profile = FingerprintProfile(
                    webgl_renderer="Intel Iris Xe",
                    canvas_mode="real",
                    behavioral_profile="human",
                )
            else:
                profile = FingerprintProfile(
                    webgl_renderer="FakeGPU",
                    canvas_mode="real",
                    behavioral_profile="human",
                )

        ok = oracle.evaluate(profile)
        results.append(
            ProbeResult(
                profile=profile,
                success=ok,
                response_type="content" if ok else "block",
                challenge_type=None,
                latency_ms=random.uniform(200, 800),
                fingerprint_consistency_score=1.0 if ok else 0.4,
            )
        )
    return results


def generate_drift_probes(oracle: SiteOracle, n: int = 50) -> list[ProbeResult]:
    """Probes under NEW rules (canvas-focused)."""
    results = []
    for i in range(n):
        is_good = i % 2 == 0
        profile = FingerprintProfile(
            webgl_renderer="Intel Iris Xe",  # no longer the issue
            canvas_mode="real" if is_good else "noise_injected",
            behavioral_profile="human",
            browser_engine="chromium",
        )
        ok = oracle.evaluate(profile)
        results.append(
            ProbeResult(
                profile=profile,
                success=ok,
                response_type="content" if ok else "block",
                challenge_type=None,
                latency_ms=random.uniform(200, 800),
                fingerprint_consistency_score=1.0,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Demo narrative
# ---------------------------------------------------------------------------

async def main():
    random.seed(42)

    banner("SENTINELSCRAPE — LIVE A/B DEMO")
    print(f"  Started: {datetime.utcnow().isoformat()}Z")
    print()
    print("  Scenario: You scrape  acme-shop.example  at scale.")
    print("  Their anti-bot vendor keeps rotating detection vectors.")
    print("  Static patches (Camoufox / undetected-chromedriver) lag by weeks.")
    print("  SentinelScrape closes that loop automatically.")

    # =====================================================================
    # PHASE 0 — Site blocks FakeGPU WebGL
    # =====================================================================
    step(0, "SITE STATE (day 0) — blocks FakeGPU WebGL renderers")

    oracle = SiteOracle(name="acme-shop.example")
    oracle.set_rules(webgl_renderer={"FakeGPU", "SwiftShader", "llvmpipe"})

    print("  Detection rule:  BLOCK if webgl_renderer ∈ {FakeGPU, SwiftShader, ...}")
    print("  Everything else: ALLOW")

    # =====================================================================
    # PHASE 1 — Probe fleet samples fingerprints
    # =====================================================================
    step(1, "PROBE FLEET — sample fingerprint matrix against the site")

    baseline_probes = generate_matrix_probes(oracle, n=100)
    success_n = sum(1 for r in baseline_probes if r.success)
    print(f"  Dispatched 100 fingerprint variants")
    print(f"  Outcomes:  {success_n} success / {100 - success_n} blocked "
          f"({success_n}%)")
    print("  (In production these come from Playwright probe nodes via Redis)")

    # =====================================================================
    # PHASE 2 — Classifier learns the signal
    # =====================================================================
    step(2, "DETECTION CLASSIFIER — which fingerprint signal causes blocks?")

    clf = DetectionClassifier(site_domain="acme-shop.example")
    clf.fit(baseline_probes)
    assert clf.is_trained

    print("  Model: RandomForest over fingerprint features")
    print("  Top signals by feature importance:")
    for feat in clf.top_features(5):
        print(f"    • {feat['feature']:<22} importance={feat['importance']:.3f}  "
              f"{bar(feat['importance'], 20)}")

    top = clf.top_features(1)[0]["feature"]
    print(f"\n  → Classifier conclusion: primary detection vector = '{top}'")

    # =====================================================================
    # PHASE 3 — Site ROTATES detection (the hard problem)
    # =====================================================================
    step(3, "DRIFT — site rotates detection overnight (canvas becomes the signal)")

    print("  BEFORE: block FakeGPU webgl")
    print("  AFTER:  block canvas_mode=noise_injected  (webgl no longer matters)")
    print()
    oracle.set_rules(canvas_mode={"noise_injected"})

    new_probes = generate_drift_probes(oracle, n=50)
    new_success = sum(1 for r in new_probes if r.success)
    print(f"  Fresh probes under new rules: {new_success}/50 success")

    # Old classifier accuracy collapses on new data
    from src.sentinel_controller.core.detection_classifier import DetectionClassifier as DC
    # Use detect_change
    drift = clf.detect_change(new_probes)

    print()
    print(f"  detection_changed : {drift['detection_changed']}")
    print(f"  confidence        : {drift['confidence']:.2f}")
    print(f"  recommended_action: {drift['recommended_action']}")
    if drift.get("changed_features"):
        print("  changed features:")
        for f in drift["changed_features"][:5]:
            print(
                f"    • {f['feature']:<20} "
                f"baseline={f['baseline_importance']:.3f} → "
                f"new={f['new_importance']:.3f}  (Δ={f['delta']:+.3f})"
            )

    if not drift["detection_changed"]:
        print("\n  [note] Drift threshold not met on this seed — forcing canvas analysis")
        changed_vector = "canvas_mode"
    else:
        changed = [f["feature"] for f in drift["changed_features"]]
        changed_vector = "canvas_mode" if "canvas_mode" in changed else changed[0]

    print(f"\n  → Alert fired. Target vector for patch generation: '{changed_vector}'")

    # =====================================================================
    # PHASE 4 — Generate candidate patches
    # =====================================================================
    step(4, "PATCH ENGINE — generate candidate mitigations for the vector")

    engine = PatchEngine()
    candidates = engine.generate_patches(changed_vector)
    print(f"  Generated {len(candidates)} candidate patches for '{changed_vector}':")
    for i, p in enumerate(candidates, 1):
        print(f"    {i}. {p.name:<28} {p.description}")
        print(f"       config = {p.config}")

    # =====================================================================
    # PHASE 5 — A/B TEST (the main event)
    # =====================================================================
    step(5, "A/B TEST — control vs each treatment (multi-arm experiment)")

    # Control = what scrapers are using TODAY (broken: noise_injected canvas)
    control_profile = FingerprintProfile(
        webgl_renderer="Intel Iris Xe",
        canvas_mode="noise_injected",  # THIS is now blocked by the site
        behavioral_profile="human",
        browser_engine="chromium",
        tls_stack="chrome_126",
    )

    print("  CONTROL arm (current production fingerprint):")
    print(f"    canvas_mode     = {control_profile.canvas_mode}   ← blocked by new rules")
    print(f"    webgl_renderer  = {control_profile.webgl_renderer}")
    print()
    print("  TREATMENT arms: each candidate patch applied to control")
    print(f"  Probes per arm:  30  |  Success threshold: 90%")
    print()

    tester = ABTester(
        min_probes=30,
        success_threshold=0.90,
        require_significance=False,  # demo: absolute rate + beat control
        concurrency=10,
    )

    experiment = await tester.run_experiment(
        domain="acme-shop.example",
        control_profile=control_profile,
        patches=candidates,
        evaluator=oracle.async_evaluate,
        probes_per_arm=30,
    )

    print("  RESULTS")
    print_arm(
        "CONTROL (current prod)",
        experiment.control.success_rate,
        experiment.control.trials,
        experiment.control.successes,
        mark="○",
    )
    for t in experiment.treatments:
        mark = "★" if experiment.winner and t.name == experiment.winner.name else " "
        print_arm(
            t.patch_name or t.name,
            t.success_rate,
            t.trials,
            t.successes,
            mark=mark,
        )

    print()
    print("  STATISTICAL COMPARISON (treatment vs control)")
    print(f"  {'patch':<28} {'rate':>7} {'lift':>8} {'p-value':>9} {'95% Wilson CI':>18} eligible")
    for row in experiment.pairwise:
        ci = row["wilson_ci_95"]
        print(
            f"  {row['patch_name']:<28} "
            f"{row['treatment_rate']:7.1%} "
            f"{row['lift']:+8.1%} "
            f"{row['p_value']:9.4f} "
            f"[{ci[0]:.0%}, {ci[1]:.0%}]".ljust(18) + "  "
            f"{'YES' if row['eligible'] or row['meets_threshold'] else 'no'}"
        )

    print()
    print(f"  → {experiment.summary}")

    winner = tester.pick_winner_patch(experiment, candidates)

    # =====================================================================
    # PHASE 6 — Deploy winner (what scrapers receive)
    # =====================================================================
    step(6, "DEPLOY — push winner to fingerprint store / WebSocket subscribers")

    if winner is None:
        print("  No patch met the threshold. Scrapers keep control profile.")
        print("  (Would page on-call + keep probing.)")
        deployed_profile = control_profile
        active_patch = None
    else:
        deployed_profile = engine.validator.apply_patch_to_profile(
            control_profile, winner
        )
        active_patch = {
            "name": winner.name,
            "config": winner.config,
            "success_rate": winner.success_rate,
        }
        print(f"  Deployed patch : {winner.name}")
        print(f"  Success rate   : {winner.success_rate:.1%}")
        print(f"  Config applied : {winner.config}")
        print()
        print("  Channels notified:")
        print("    • Redis pub/sub  patches:acme-shop.example")
        print("    • WebSocket      /ws/v1/patches  → live scrapers")
        print("    • Postgres       active_patches + fingerprint_history")

    # =====================================================================
    # PHASE 7 — Scraper-facing API response
    # =====================================================================
    step(7, "SCRAPER CLIENT — what a crawler gets from POST /api/v1/fingerprint")

    api_response = {
        "domain": "acme-shop.example",
        "recommended_profile": deployed_profile.to_dict(),
        "active_patch": active_patch,
        "detection_status": "changed_recently" if winner else "under_investigation",
        "confidence": winner.success_rate if winner else 0.2,
        "estimated_success_rate": winner.success_rate if winner else experiment.control.success_rate,
        "last_updated": datetime.utcnow().isoformat() + "Z",
    }

    print("  {")
    print(f'    "domain": "{api_response["domain"]}",')
    print(f'    "detection_status": "{api_response["detection_status"]}",')
    print(f'    "confidence": {api_response["confidence"]:.2f},')
    print(f'    "estimated_success_rate": {api_response["estimated_success_rate"]:.2f},')
    if active_patch:
        print(f'    "active_patch": {{"name": "{active_patch["name"]}", '
              f'"success_rate": {active_patch["success_rate"]:.2f}}},')
    print(f'    "recommended_profile.canvas_mode": '
          f'"{deployed_profile.canvas_mode}",')
    print(f'    "recommended_profile.webgl_renderer": '
          f'"{deployed_profile.webgl_renderer}"')
    print("  }")

    # Verify production profile now works
    ok = oracle.evaluate(deployed_profile)
    print()
    print(f"  Live check of deployed profile against site oracle: "
          f"{'ALLOWED ✓' if ok else 'BLOCKED ✗'}")

    # =====================================================================
    # PHASE 8 — Second A/B: prove a BAD patch loses
    # =====================================================================
    step(8, "NEGATIVE CONTROL — A/B proves a bad patch is rejected")

    # Only offer the bad canvas patch as candidate against control that already fails
    bad_only = [c for c in candidates if c.name == "canvas_noise_injected"]
    if not bad_only:
        bad_only = candidates[-1:]

    # Control that already works (real canvas)
    good_control = FingerprintProfile(
        webgl_renderer="Intel Iris Xe",
        canvas_mode="real",
        behavioral_profile="human",
    )
    # Force a bad treatment: inject noise (blocked)
    from src.shared.models import PatchCandidate

    poison = PatchCandidate(
        name="canvas_poison_noise",
        target_vector="canvas_mode",
        description="Intentionally bad: noise canvas under current rules",
        patch_func=lambda p: FingerprintProfile.from_dict(
            {**p.to_dict(), "canvas_mode": "noise_injected"}
        ),
        config={"canvas_mode": "noise_injected"},
    )

    neg = await tester.run_experiment(
        domain="acme-shop.example",
        control_profile=good_control,
        patches=[poison],
        evaluator=oracle.async_evaluate,
        probes_per_arm=30,
    )
    print_arm("CONTROL (canvas=real)", neg.control.success_rate,
              neg.control.trials, neg.control.successes, "○")
    for t in neg.treatments:
        print_arm(t.patch_name or t.name, t.success_rate, t.trials, t.successes, "✗")
    print(f"\n  → {neg.summary}")
    print("  Lesson: A/B does not deploy patches that make things worse.")

    # =====================================================================
    # Summary card
    # =====================================================================
    banner("WHAT THIS REPO IS FOR — QUICK CARD")
    print(
        """
  WHO USES THIS
  ─────────────
  • Scraping / data platform teams fighting Cloudflare, DataDome, Akamai,
    PerimeterX where static stealth libs break every few weeks
  • Price intelligence / SERP / travel / e-com monitoring companies
  • Security researchers studying anti-bot detection signals
  • Infra teams who want a control-plane for fingerprint "fleet health"

  WHEN TO USE IT
  ──────────────
  ✓ You scrape many domains and detection keeps shifting
  ✓ You already run browsers (Playwright/Puppeteer) at scale
  ✓ You need automatic "what changed?" + "what fix works?"
  ✓ You want scrapers to pull a live recommended fingerprint via API

  ✗ Single one-off scrape of a soft site          → overkill
  ✗ You need to solve CAPTCHAs                    → out of scope
  ✗ You need guaranteed access to every site      → impossible; this
                                                    raises success rate
                                                    and shortens MTTR

  FEATURES PEOPLE ACTUALLY CALL
  ─────────────────────────────
  1. POST /api/v1/fingerprint     → "give me the best profile for X.com"
  2. WS  /ws/v1/patches           → "push me fixes the moment they deploy"
  3. Probe fleet + scheduler      → continuous measurement, not gut feel
  4. Detection classifier         → names the vector that is blocking you
  5. A/B patch validation         → only ship fixes proven better than control
  6. Scraper SDK (SentinelClient) → drop-in for existing crawlers

  THE LOOP (why it's better than Camoufox alone)
  ──────────────────────────────────────────────
     Camoufox/uc  = static patch  (breaks → wait for community PR)
     SentinelScrape = measure → learn → A/B → deploy → measure
"""
    )

    banner("DEMO COMPLETE")
    if winner:
        print(f"  Winner deployed: {winner.name} @ {winner.success_rate:.0%} success")
    print(f"  Experiment id  : {experiment.experiment_id}")
    print()
    print("  Re-run anytime:  python scripts/demo_ab_test.py")
    print("  Unit tests:      pytest tests/test_ab_tester.py -v")
    print()
    return 0 if winner else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
