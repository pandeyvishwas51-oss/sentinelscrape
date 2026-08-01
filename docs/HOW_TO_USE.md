# How to use SentinelScrape

This guide is for anyone who clones the repo and wants to **actually use it**.

Repository: https://github.com/pandeyvishwas51-oss/sentinelscrape

---

## What you are installing

| Piece | Role |
|-------|------|
| **Controller** | API + ML + A/B + scheduler (`python -m src.sentinel_controller.main`) |
| **Probe node** | Browser workers that test fingerprints (`python -m src.probe_node.main`) |
| **Your scrapers** | Call the Fingerprint API (or use `SentinelClient`) — you keep writing scrapers |

You do **not** replace your scrapers. You **ask SentinelScrape which fingerprint to use**.

---

## Path A — Understand the product (5 minutes, no Docker)

```bash
git clone https://github.com/pandeyvishwas51-oss/sentinelscrape.git
cd sentinelscrape
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python scripts/demo_ab_test.py
```

You will see: probe → classify → drift → patches → **A/B winner** → “what scrapers receive”.

No Postgres, Redis, or Playwright browsers required for this path.

---

## Path B — Run the real stack (local)

### Prerequisites

- Python **3.11+**
- **Docker** (for Postgres + Redis) — recommended  
  *or* install Postgres 15 + Redis 7 yourself
- ~2 GB free RAM for probe browsers later

### 1. Clone & install

```bash
git clone https://github.com/pandeyvishwas51-oss/sentinelscrape.git
cd sentinelscrape
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Optional (for real browser probes):

```bash
python -m playwright install chromium firefox
```

### 2. Start infrastructure

```bash
docker compose up -d postgres redis
# wait a few seconds for health
```

### 3. Start the controller

```bash
python -m src.sentinel_controller.main
```

Check:

```bash
curl http://localhost:8000/health
# → {"status":"healthy","version":"1.0.0"}
```

Open interactive API docs: http://localhost:8000/docs

### 4. Start at least one probe node

New terminal (same venv):

```bash
source .venv/bin/activate
export REDIS_URL=redis://localhost:6379/0
export CONTROLLER_URL=http://localhost:8000
python -m src.probe_node.main
```

### 5. Register a site to monitor

```bash
curl -X POST http://localhost:8000/api/v1/admin/targets \
  -H "Content-Type: application/json" \
  -H "X-Sentinel-API-Key: $ADMIN_API_KEY" \
  -d '{
    "domain": "httpbin.org",
    "url": "https://httpbin.org/get",
    "active": true,
    "probe_interval_minutes": 5
  }'
```

Notes:
- `url` host must match `domain` (or be a subdomain).
- Private / loopback / cloud-metadata URLs are rejected (SSRF protection).
- If `ADMIN_API_KEY` is set in `.env`, the header is required on **all** `/admin/*` routes.
- For production, set `ALLOW_UNAUTHENTICATED_ADMIN=false`.

Only probe sites you own or are allowed to test.

### 6. (Optional) Seed demo data

```bash
python scripts/seed_test_data.py
```

### 7. Pull a fingerprint (what scrapers do)

```bash
curl -X POST http://localhost:8000/api/v1/fingerprint \
  -H "Content-Type: application/json" \
  -d '{
    "target_domain": "httpbin.org",
    "required_success_rate": 0.0
  }'
```

### 8. Verify everything

```bash
python scripts/verify.py
```

---

## Path C — One-command Docker (controller + probes)

```bash
git clone https://github.com/pandeyvishwas51-oss/sentinelscrape.git
cd sentinelscrape
cp .env.example .env
docker compose up --build
```

API: http://localhost:8000/docs

Scale probes:

```bash
docker compose up -d --scale probe-node=3
```

---

## Path D — Use from YOUR scraper (the real integration)

### Install / path

If the package is cloned next to your project:

```python
# PYTHONPATH includes sentinelscrape root, or pip install -e /path/to/sentinelscrape
from src.scraper_client import SentinelClient
```

### Async example (Playwright)

```python
import asyncio
from playwright.async_api import async_playwright
from src.scraper_client import SentinelClient

async def main():
    client = SentinelClient("http://localhost:8000")

    # 1) Ask SentinelScrape for the best fingerprint for this domain
    fp = await client.get_fingerprint(
        "httpbin.org",
        required_success_rate=0.0,  # raise to 0.9+ in production
    )

    profile = fp["recommended_profile"]
    opts = client.apply_profile_to_playwright_context_options(profile)

    # 2) Open browser with that profile
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(**{k: v for k, v in opts.items() if v})
        page = await context.new_page()
        await page.goto("https://httpbin.org/get")
        print(await page.title())
        await browser.close()

asyncio.run(main())
```

### Live patches (optional)

```python
async def on_patch(msg: dict):
    print("New patch for", msg.get("domain"), msg.get("patch"))
    # refresh local fingerprint cache / restart contexts

await client.subscribe_patches(["httpbin.org"], on_patch)
```

### REST-only (any language)

```http
POST /api/v1/fingerprint
Content-Type: application/json

{"target_domain": "example.com", "required_success_rate": 0.95}
```

Use `recommended_profile` fields (`user_agent`, `viewport`, `browser_engine`, etc.) in your stack (Playwright, Puppeteer, Selenium).

---

## Checklist: “I want this in my company crawler fleet”

- [ ] Run Path A once so the team understands the loop  
- [ ] Deploy controller + Redis + Postgres (Docker or K8s under `k8s/`)  
- [ ] Run N probe nodes (scale with traffic / number of domains)  
- [ ] Register every important domain via `/api/v1/admin/targets`  
- [ ] Change scrapers to **always** call fingerprint API before crawl  
- [ ] Set `required_success_rate` to your SLO (e.g. `0.9`)  
- [ ] Optional: set `ADMIN_API_KEY` in `.env` for admin routes  
- [ ] Optional: subscribe scrapers to WebSocket for urgent patches  
- [ ] Monitor `/ready`, `detection_alerts`, and probe success rates  

---

## Environment variables (important ones)

Copy from `.env.example`:

| Variable | Default idea | Meaning |
|----------|----------------|---------|
| `DATABASE_URL` | local Postgres | Results, patches, targets |
| `REDIS_URL` | local Redis | Jobs, cache, pub/sub |
| `API_PORT` | `8000` | Controller port |
| `ADMIN_API_KEY` | empty | If set, required for admin APIs |
| `PATCH_SUCCESS_THRESHOLD` | `0.9` | A/B must beat this to deploy |
| `CLASSIFIER_MIN_SAMPLES` | `50` | Min probes before training |
| `PROBE_TIMEOUT_SECONDS` | `30` | Per probe timeout |
| `CONTROLLER_URL` | for probe nodes | Where probes think API lives |

---

## Common questions

**Do I need to rewrite all scrapers?**  
No. Add one API call (or SDK call) before launch browser / request.

**Does this bypass Cloudflare automatically forever?**  
No. It **measures**, **detects changes**, and **promotes proven fingerprints**. Success rate goes up; nothing is guaranteed.

**Can I probe any website?**  
Only sites you have permission to test. Abuse can get you blocked or worse.

**What if there is no fingerprint yet?**  
API returns `404` until probes/history exist. Seed data, wait for scheduler, or lower `required_success_rate`.

**Minimal hardware?**  
Controller: light. Each probe node: RAM for Chromium (1–2 GB+). Start with 1 probe.

---

## Next docs

- [API.md](./API.md) — full HTTP/WS reference  
- [DEPLOYMENT.md](./DEPLOYMENT.md) — production / K8s  
- [USE_CASES.md](./USE_CASES.md) — who / when  
- [VERIFICATION.md](./VERIFICATION.md) — how to know it works  
- [GITHUB_SEO.md](./GITHUB_SEO.md) — maintainers: stars & discovery  

---

## Support

- Issues: https://github.com/pandeyvishwas51-oss/sentinelscrape/issues  
- Star the repo if it helps: https://github.com/pandeyvishwas51-oss/sentinelscrape  
