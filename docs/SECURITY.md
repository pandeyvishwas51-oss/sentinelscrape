# Security hardening notes

## What this release fixes

### 1. SSRF via probe targets (critical)

Anyone who could register a target (or inject a Redis `probe_jobs` entry)
could previously force Playwright workers to visit internal URLs such as:

- `http://127.0.0.1:...`
- `http://169.254.169.254/latest/meta-data/` (cloud instance metadata)
- RFC1918 ranges (`10/8`, `192.168/16`, `172.16/12`)

**Mitigation:** `src/shared/url_safety.py` validates URLs at:

1. Admin target registration (`POST /api/v1/admin/targets`)
2. Scheduler dispatch (skip unsafe targets)
3. Probe execution (fail closed even if a bad job is already queued)

Also requires URL host to match the registered domain so
`domain=shop.example` + `url=http://169.254.169.254/...` is rejected.

### 2. Incomplete admin authentication (high)

Previously:

- Auth was skipped entirely when `ADMIN_API_KEY` was empty (default)
- `GET /admin/targets` and `GET /admin/probe-nodes` never checked the key
  even when a key *was* configured

**Mitigation:** `require_admin()` on all `/admin/*` routes, constant-time
key compare, and `ALLOW_UNAUTHENTICATED_ADMIN` for explicit local-dev opt-in.
Production should set:

```bash
ADMIN_API_KEY=<long-random-secret>
ALLOW_UNAUTHENTICATED_ADMIN=false
```

### 3. Readiness / CORS flow gaps (medium)

- `/ready` now returns **HTTP 503** when DB or Redis is down (K8s-friendly)
- CORS no longer pairs `allow_origins=["*"]` with `allow_credentials=True`
- Probe-node listing uses Redis `SCAN` instead of blocking `KEYS`

## Recommended production settings

See `.env.example` and `docs/DEPLOYMENT.md`.
