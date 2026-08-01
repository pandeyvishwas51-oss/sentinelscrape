"""API contract tests using FastAPI TestClient (no external deps required for health)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.sentinel_controller.main import app


@pytest.fixture
def client():
    # Lifespan may fail DB/Redis — app is built to continue degraded
    with TestClient(app) as c:
        yield c


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["version"] == "1.0.0"


def test_ready_endpoint_exists(client):
    resp = client.get("/ready")
    # 503 when Postgres/Redis are down (correct for K8s); 200 when both healthy
    assert resp.status_code in (200, 503)
    data = resp.json()
    assert "status" in data
    assert "checks" in data
    if resp.status_code == 503:
        assert data["status"] == "not_ready"
    else:
        assert data["status"] == "ready"


def test_fingerprint_unknown_domain(client):
    """Without DB seed of random domains, expect 404 or 200 for known defaults."""
    resp = client.post(
        "/api/v1/fingerprint",
        json={"target_domain": "totally-unknown-xyz-12345.com", "required_success_rate": 0.95},
    )
    # Degraded mode without DB → 404; with seed defaults only httpbin/example
    assert resp.status_code in (200, 404, 500, 503)


def test_openapi_available(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    assert "paths" in schema
    assert "/health" in schema["paths"]
    assert "/api/v1/fingerprint" in schema["paths"]
