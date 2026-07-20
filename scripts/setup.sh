#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> SentinelScrape setup"
echo "Working directory: $ROOT"

if ! command -v python3 >/dev/null; then
  echo "python3 is required" >&2
  exit 1
fi

python3 -m pip install -e ".[dev]"
python3 -m playwright install chromium firefox || true

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

if command -v docker >/dev/null; then
  echo "==> Starting Postgres + Redis"
  docker compose up -d postgres redis
  echo "Waiting for health..."
  sleep 6
else
  echo "Docker not found — skip infrastructure start"
fi

echo ""
echo "Setup complete."
echo "  Start controller:  python -m src.sentinel_controller.main"
echo "  Start probe node:  python -m src.probe_node.main"
echo "  Full stack:        docker compose up --build"
echo "  Verify:            python scripts/verify.py"
echo "  Unit tests:        pytest tests/ -v --ignore=tests/integration"
