# Contributing to SentinelScrape

Thanks for helping make adaptive fingerprinting better.

## Quick path for a first PR

1. Fork + clone
2. `python3 -m venv .venv && source .venv/bin/activate`
3. `pip install -e ".[dev]"`
4. `pytest tests/ -v --ignore=tests/integration`
5. Make a focused change + add/adjust tests
6. Open a PR with: **what / why / how tested**

## High-value contributions (great for stars + users)

| Area | Examples |
|------|----------|
| Patch library | New mitigations in `PATCH_LIBRARY` for canvas, WebGL, TLS, behavior |
| Probe signals | Better response classification (DataDome / Akamai markers) |
| Docs | Real-world writeups, architecture diagrams, blog-ready demos |
| Observability | Prometheus metrics, Grafana JSON |
| Workers | curl-impersonate / JA4 probe node |
| Bugs | Failing domain patterns + minimal repro |

## Code style

- Python 3.11+, type hints where practical
- Keep modules focused; prefer small pure functions for scoring/stats
- No secrets in repo; use `.env.example`

## Security & ethics

- Do not submit exploits targeting third-party sites without authorization
- Prefer synthetic `SiteOracle` demos and owned test targets
- Frame features as measurement / research for legitimate crawling

## Commit messages

Prefer:

```text
feat(ab): wilson CI in experiment summary
fix(probe): handle 1020 cloudflare HTML
docs(readme): clarify control-plane positioning
```
