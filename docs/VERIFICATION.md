# Verification Plan

## 1. Unit tests (no Docker)

```bash
pip install -e ".[dev]"
pytest tests/ -v --ignore=tests/integration
```

Must pass:

- Detection classifier learns webgl signal  
- Drift detection flags canvas_mode shift  
- Patch generator returns callable candidates  
- Response classifier maps challenge/block/content  
- `/health` returns healthy  

## 2. Stack verification

```bash
docker compose up -d --build
sleep 15
python scripts/verify.py
```

Checklist implemented in `scripts/verify.py`:

| Check | Meaning |
|-------|---------|
| API Health | Controller process up |
| Database Schema | All tables present |
| Redis Connection | Ping OK |
| Probe Node Registration | Keyspace accessible |
| Job Queue | Queue key operable |
| Fingerprint API | Contract 200/404 |
| End-to-End Flow | Admin target register |

## 3. Manual loop

```bash
# Terminal A
python -m src.sentinel_controller.main

# Terminal B
python -m src.probe_node.main

# Register + seed
curl -X POST localhost:8000/api/v1/admin/targets \
  -H 'Content-Type: application/json' \
  -d '{"domain":"httpbin.org","url":"https://httpbin.org/get"}'

python scripts/seed_test_data.py

# After scheduler tick (~10s) inspect
# SELECT COUNT(*) FROM probe_results;
# curl fingerprint API
```

## 4. Anti-bot verification (optional, real sites)

Only on sites you own or have permission to test:

1. Add domain via admin API  
2. Wait for probes + ≥50 samples  
3. Watch `detection_alerts` and `active_patches`  
4. Confirm scraper client WebSocket receives patch  

## Success criteria

| Layer | Pass condition |
|-------|----------------|
| Core ML | Classifier + drift unit tests green |
| Control plane | Health + OpenAPI available |
| Data plane | Schema + Redis OK |
| Closed loop | Jobs enqueued, results stored, fingerprint returned |
