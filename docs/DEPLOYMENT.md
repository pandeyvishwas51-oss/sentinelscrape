# Deployment Guide

## Local (Docker Compose)

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
curl http://localhost:8000/health
python scripts/verify.py
```

Scale probes:
```bash
docker compose up -d --scale probe-node=5
```

Optional Weaviate:
```bash
docker compose --profile full up -d
```

## Bare metal / VM

1. Install Python 3.11+  
2. `pip install -e ".[dev]"` and `playwright install chromium firefox`  
3. Run managed Postgres 15 + Redis 7  
4. Apply `migrations/001_initial.sql` (or let controller bootstrap on first connect)  
5. Start controller: `python -m src.sentinel_controller.main`  
6. Start N probe nodes with unique `NODE_ID`  

## Kubernetes

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/postgres-deployment.yaml
kubectl apply -f k8s/redis-deployment.yaml
kubectl apply -f k8s/controller-deployment.yaml
kubectl apply -f k8s/probe-node-daemonset.yaml
```

Adjust images, secrets, and storage classes for your cluster. Manifests are a starting point for MVP, not hardened production.

## Environment

| Variable | Default | Notes |
|----------|---------|-------|
| `DATABASE_URL` | local postgres | asyncpg DSN |
| `REDIS_URL` | local redis | jobs + cache |
| `API_PORT` | 8000 | |
| `ADMIN_API_KEY` | empty | if set, required on **all** `/admin/*` routes |
| `ALLOW_UNAUTHENTICATED_ADMIN` | `true` | set `false` in shared/prod so missing keys fail closed |
| `CORS_ORIGINS` | `*` | comma-separated; avoid `*` with credentials |
| `PROBE_URL_RESOLVE_DNS` | `true` | reject probe targets resolving to private/link-local IPs |
| `CLASSIFIER_MIN_SAMPLES` | 50 | before training |
| `PATCH_SUCCESS_THRESHOLD` | 0.9 | accept patch |
| `PROBE_TIMEOUT_SECONDS` | 30 | per probe |

## Observability

- `/health` — liveness (always 200 if process is up)  
- `/ready` — readiness; returns **503** when DB or Redis is down  
- Structured logs via standard library logging  
- Table `detection_alerts` for change events  
- Redis keys `probe_nodes:*` for fleet status  

## Production hardening checklist

- [ ] Set a strong `ADMIN_API_KEY` and `ALLOW_UNAUTHENTICATED_ADMIN=false`  
- [ ] Set explicit `CORS_ORIGINS` (not `*`)  
- [ ] TLS termination (ingress / reverse proxy)  
- [ ] Non-default DB passwords + secrets manager  
- [ ] Network policy: probes cannot reach cloud metadata / internal CIDRs  
- [ ] Rate-limit public fingerprint API  
- [ ] Separate Redis DB indexes for prod  
- [ ] Persistent volume for `CLASSIFIER_MODEL_PATH`  
- [ ] Alerting on detection_alerts insert rate  
- [ ] Confirm `/ready` is wired as the K8s readinessProbe (expects 503 when not ready) 
