.PHONY: help install setup up down test test-unit test-integration verify seed logs clean

help:
	@echo "SentinelScrape targets:"
	@echo "  make install     - Install Python deps + Playwright browsers"
	@echo "  make setup       - Full local setup (deps + docker stack)"
	@echo "  make up          - Start docker-compose stack"
	@echo "  make down        - Stop docker-compose stack"
	@echo "  make test        - Run all unit tests"
	@echo "  make test-unit   - Run unit tests only"
	@echo "  make test-integration - Run integration tests (needs stack)"
	@echo "  make verify      - Run verification script against local stack"
	@echo "  make seed        - Seed test data"
	@echo "  make logs        - Tail controller + probe logs"
	@echo "  make clean       - Remove caches and build artifacts"

install:
	python3 -m pip install -e ".[dev]"
	python3 -m playwright install chromium firefox || true

setup: install
	cp -n .env.example .env || true
	docker compose up -d postgres redis
	@echo "Waiting for Postgres..."
	@sleep 5
	@echo "Setup complete. Run: make up"

up:
	docker compose up -d --build

down:
	docker compose down

test test-unit:
	python3 -m pytest tests/ -v --ignore=tests/integration -q

test-integration:
	python3 -m pytest tests/integration/ -v --timeout=120

verify:
	python3 scripts/verify.py

seed:
	python3 scripts/seed_test_data.py

logs:
	docker compose logs -f controller probe-node

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache dist build *.egg-info
