# SentinelScrape API

Base URL: `http://localhost:8000`

## Health

### `GET /health`
Liveness. Always 200 if process is up.

```json
{"status": "healthy", "version": "1.0.0"}
```

### `GET /ready`
Readiness. Checks Postgres + Redis.

```json
{"status": "ready", "checks": {"database": true, "redis": true}}
```

---

## Fingerprints

### `POST /api/v1/fingerprint`

Primary scraper entrypoint.

**Request**
```json
{
  "target_domain": "example.com",
  "required_success_rate": 0.95,
  "preferred_browser": "chromium"
}
```

**Response 200**
```json
{
  "domain": "example.com",
  "recommended_profile": { "tls_stack": "chrome_126", "browser_engine": "chromium", "...": "..." },
  "active_patch": null,
  "detection_status": "stable",
  "last_updated": "2026-07-20T12:00:00",
  "confidence": 0.92,
  "estimated_success_rate": 0.97
}
```

**404** — no profile meets the success threshold / never probed.

### `POST /api/v1/fingerprint/batch`
```json
{"domains": ["a.com", "b.com"]}
```

### `GET /api/v1/fingerprint/{domain}/history?limit=50`

---

## Detections

### `GET /api/v1/detections/{domain}`
Classifier status, sample counts, top features.

### `GET /api/v1/detections/{domain}/alerts?resolved=false`
### `POST /api/v1/detections/{domain}/alerts/{id}/resolve`

---

## Patches

### `GET /api/v1/patches`
### `GET /api/v1/patches/{domain}`

---

## Admin

Header (optional): `X-Sentinel-API-Key: <ADMIN_API_KEY>`

### `POST /api/v1/admin/targets`
```json
{
  "domain": "httpbin.org",
  "url": "https://httpbin.org/get",
  "active": true,
  "probe_interval_minutes": 5
}
```

### `GET /api/v1/admin/targets`
### `DELETE /api/v1/admin/targets/{domain}`
### `GET /api/v1/admin/probe-nodes`

---

## WebSocket

### `WS /ws/v1/patches`

**Subscribe**
```json
{"action": "subscribe", "domain": "example.com"}
```
Use `"*"` for all domains.

**Ack**
```json
{"status": "subscribed", "domain": "example.com"}
```

**Patch event**
```json
{
  "domain": "example.com",
  "patch": "canvas_use_real",
  "config": {"canvas_mode": "real"},
  "success_rate": 0.93,
  "deployed_at": "2026-07-20T12:00:00"
}
```

**Ping**
```json
{"action": "ping"}
→ {"status": "pong"}
```
