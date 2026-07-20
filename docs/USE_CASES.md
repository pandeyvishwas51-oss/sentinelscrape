# Who uses SentinelScrape — and when

## One-sentence pitch

**SentinelScrape is a control plane that continuously measures which browser fingerprints work against protected sites, detects when anti-bot rules change, A/B-tests fixes, and pushes winners to your scrapers — automatically.**

It is *not* another stealth browser. It is the system that decides *what* fingerprint your scrapers should use *today*.

---

## Who this is for

| Persona | Why they care |
|---------|----------------|
| **Scraping platform / data eng teams** | MTTR when Cloudflare/DataDome rotates detection drops from days/weeks to hours |
| **Price intelligence / SERP / travel / e-com monitors** | Fleet success rate becomes a managed SLO, not tribal knowledge |
| **Anti-bot researchers** | Feature-importance + drift reports name the actual detection vector |
| **Platform / infra for crawler fleets** | Single fingerprint API + WebSocket instead of forking Camoufox every release |

## Who this is *not* for

- One-off scrapes of soft sites with no protection  
- Teams that need CAPTCHA solving (out of scope)  
- Anyone expecting **guaranteed** access to every protected site  
- Pure TLS/JA4 research without browser automation (MVP uses Playwright; TLS spoof is a planned worker type)

---

## Features people actually use

### 1. Fingerprint API (primary)
```http
POST /api/v1/fingerprint
{"target_domain": "shop.example", "required_success_rate": 0.95}
```
Scrapers call this **before** crawling. Response = best known profile + active patch + confidence.

### 2. Live patch WebSocket
```text
WS /ws/v1/patches
{"action":"subscribe","domain":"shop.example"}
```
When A/B promotes a winner, crawlers update mid-flight without redeploy.

### 3. Probe fleet + scheduler
Continuous multi-dimensional fingerprint experiments → labeled outcomes in Postgres.

### 4. Detection classifier
Random forest maps fingerprint features → success/block. Answers: *“what signal is burning us?”*

### 5. Drift detection
Compares feature-importance windows. Fires when the site’s rules change.

### 6. A/B patch validation (this doc’s focus)
Multi-arm experiment: **control (current prod)** vs **candidate patches**.  
Only deploy if treatment beats control **and** meets success threshold.

### 7. Scraper SDK
```python
from src.scraper_client import SentinelClient
fp = await client.get_fingerprint("shop.example")
opts = client.apply_profile_to_playwright_context_options(fp["recommended_profile"])
```

---

## How A/B testing works

```
                 ┌─────────────────────────────────────┐
                 │  Detection change alert             │
                 │  (e.g. canvas_mode now matters)     │
                 └─────────────────┬───────────────────┘
                                   ▼
                 PatchEngine.generate_patches(vector)
                                   │
           ┌───────────────────────┼───────────────────────┐
           ▼                       ▼                       ▼
     treatment A             treatment B             treatment C
     canvas=real           canvas=spoofed          canvas=noise
           │                       │                       │
           └───────────────────────┼───────────────────────┘
                                   ▼
              ABTester: N probes per arm against target
                                   │
                    control = current production profile
                                   ▼
              stats: success_rate, lift, Wilson CI, z-test
                                   ▼
              Winner if rate ≥ PATCH_SUCCESS_THRESHOLD
                    AND rate ≥ control
                                   ▼
              Deploy → active_patches + Redis pub/sub + WS
```

### Decision rules

| Condition | Result |
|-----------|--------|
| Treatment success ≥ threshold **and** ≥ control | **Deploy winner** |
| Treatment worse than control | **Reject** (negative control) |
| All arms below threshold | **No deploy** — keep probing / alert humans |

### Stats reported

- Success rate per arm  
- Lift (treatment − control)  
- Two-proportion z-test p-value  
- 95% Wilson confidence interval  

---

## When to run the demo

```bash
source .venv/bin/activate
python scripts/demo_ab_test.py
```

Offline end-to-end story with a `SiteOracle` (simulated anti-bot). No Docker required.

```bash
pytest tests/test_ab_tester.py -v
```

---

## Mental model vs alternatives

| Tool | Role |
|------|------|
| Camoufox / undetected-chromedriver / nodriver | **Static** stealth implementations |
| cloudscraper | HTTP-level CF helpers |
| **SentinelScrape** | **Adaptive control plane** that chooses/validates fingerprints over time |

Use stealth browsers *as probe engines and scraper engines*. Use SentinelScrape to decide *which configuration is currently winning*.
