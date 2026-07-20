# SentinelScrape — System Architecture

## Problem

Anti-bot vendors continuously rotate detection vectors. Community stealth libraries hardcode last month’s patches. The feedback loop is manual and slow.

## Solution

SentinelScrape is a closed control loop:

```
Targets → Probe matrix → Labeled outcomes → Classifier
    ↑                                           │
    └──── Deploy fingerprint/patch ← Drift? ←───┘
```

## Components

### 1. Sentinel Controller (`src/sentinel_controller`)

- **FastAPI** REST + WebSocket API
- **ProbeScheduler** — every ~10s: select active targets, enqueue fingerprint variants, ingest results, retrain classifiers, generate patches on drift
- **DetectionClassifier** — per-domain `RandomForestClassifier` over fingerprint features; `detect_change()` compares feature-importance vectors and accuracy collapse
- **PatchEngine / PatchValidator** — library of known mitigations per vector; dry-run or live A/B validation
- **FingerprintStore** — Postgres + Redis-cached “best known profile” per domain

### 2. Probe Node (`src/probe_node`)

- Pulls jobs from Redis list `probe_jobs`
- Launches Playwright (Chromium/Firefox) with profile-driven init scripts
- Classifies HTTP/HTML into `content | challenge | block | rate_limit | error`
- Scores cross-signal consistency
- Pushes results to Redis list `probe_results`

### 3. Scraper Client (`src/scraper_client`)

- Thin async HTTP client for `/api/v1/fingerprint`
- Optional WebSocket subscriber for urgent patches
- Helper to map profiles → Playwright context options

### 4. Data stores

| Store | Use |
|-------|-----|
| PostgreSQL | targets, probe_results, alerts, active_patches, fingerprint_history, analysis meta |
| Redis | job queues, node registry, fingerprint cache, pub/sub for patches |
| Weaviate (optional profile `full`) | reserved for LiveRAG / similar-vector retrieval |

## Fingerprint dimensions

| Layer | Examples |
|-------|----------|
| Transport | `tls_stack`, `http2_settings` |
| Engine | `browser_engine`, `browser_version` |
| JS env | UA, viewport, platform, concurrency, webdriver |
| Canvas/WebGL | `canvas_mode`, `webgl_renderer` |
| Behavior | `human` / `instant` / `jittered` |

## Probe matrix

Full factorial over all dimensions is expensive. MVP uses a **curated orthogonal set** (~12 profiles/tick), capped by `PROBE_MATRIX_MAX_PROFILES`.

## Detection change protocol

1. Collect ≥ `CLASSIFIER_MIN_SAMPLES` new results since last analysis  
2. Fit / update domain RF  
3. On new window: retrain temp model; compare importances + baseline accuracy  
4. If changed → insert `detection_alerts`, generate candidate patches  
5. Validate (threshold `PATCH_SUCCESS_THRESHOLD`) → write `active_patches` + pub/sub  

## Security notes

- Optional `ADMIN_API_KEY` gates admin routes  
- Scrapers should not receive raw probe credentials  
- Probe nodes only need Redis + outbound HTTP to targets  

## Scaling

- Scale probe-nodes horizontally (`docker compose up --scale probe-node=N`)  
- K8s DaemonSet for probes, Deployment for controller  
- Scheduler is single-writer; for multi-controller use Redis locks (future)

## Non-goals (MVP)

- Full JA4 spoofing stack (documented as future: custom TLS via curl-impersonate / uTLS)  
- Solving CAPTCHAs  
- Guaranteeing access to any protected site  
