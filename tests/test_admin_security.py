"""Admin auth + target SSRF rejection API tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from src.sentinel_controller import config as config_mod
from src.sentinel_controller.api import auth as auth_mod
from src.sentinel_controller.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_admin_warning():
    auth_mod._warned_open_admin = False
    yield
    auth_mod._warned_open_admin = False


def test_ready_returns_503_when_deps_down(client):
    """Without live Postgres/Redis, readiness must fail closed for orchestrators."""
    resp = client.get("/ready")
    # Local unit env usually has no DB/Redis → 503; if both are up → 200
    assert resp.status_code in (200, 503)
    data = resp.json()
    assert "checks" in data
    if resp.status_code == 503:
        assert data["status"] == "not_ready"
        assert data["checks"]["database"] is False or data["checks"]["redis"] is False


def test_admin_rejects_ssrf_target(client, monkeypatch):
    monkeypatch.setattr(config_mod.settings, "ADMIN_API_KEY", None)
    monkeypatch.setattr(config_mod.settings, "ALLOW_UNAUTHENTICATED_ADMIN", True)
    monkeypatch.setattr(config_mod.settings, "PROBE_URL_RESOLVE_DNS", False)

    resp = client.post(
        "/api/v1/admin/targets",
        json={
            "domain": "evil.internal",
            "url": "http://127.0.0.1:8200/secret",
            "active": True,
        },
    )
    assert resp.status_code == 400
    assert "blocked" in resp.json()["detail"].lower() or "127.0.0.1" in resp.json()["detail"]


def test_admin_rejects_domain_url_mismatch(client, monkeypatch):
    monkeypatch.setattr(config_mod.settings, "ADMIN_API_KEY", None)
    monkeypatch.setattr(config_mod.settings, "ALLOW_UNAUTHENTICATED_ADMIN", True)
    monkeypatch.setattr(config_mod.settings, "PROBE_URL_RESOLVE_DNS", False)

    resp = client.post(
        "/api/v1/admin/targets",
        json={
            "domain": "shop.example",
            "url": "https://totally-other-site.com/",
            "active": True,
        },
    )
    assert resp.status_code == 400
    assert "does not match" in resp.json()["detail"]


def test_admin_requires_key_when_configured(client, monkeypatch):
    monkeypatch.setattr(config_mod.settings, "ADMIN_API_KEY", "super-secret-key")
    monkeypatch.setattr(config_mod.settings, "ALLOW_UNAUTHENTICATED_ADMIN", False)

    resp = client.get("/api/v1/admin/targets")
    assert resp.status_code == 401

    resp_ok_header = client.get(
        "/api/v1/admin/targets",
        headers={"X-Sentinel-API-Key": "wrong-key"},
    )
    assert resp_ok_header.status_code == 401


def test_admin_list_accepts_valid_key(client, monkeypatch):
    monkeypatch.setattr(config_mod.settings, "ADMIN_API_KEY", "super-secret-key")

    with patch(
        "src.sentinel_controller.db.postgres.fetch",
        new_callable=AsyncMock,
        return_value=[],
    ):
        resp = client.get(
            "/api/v1/admin/targets",
            headers={"X-Sentinel-API-Key": "super-secret-key"},
        )
    assert resp.status_code == 200
    assert resp.json()["targets"] == []


def test_admin_fails_closed_without_key_when_disallowed(client, monkeypatch):
    monkeypatch.setattr(config_mod.settings, "ADMIN_API_KEY", None)
    monkeypatch.setattr(config_mod.settings, "ALLOW_UNAUTHENTICATED_ADMIN", False)

    resp = client.get("/api/v1/admin/targets")
    assert resp.status_code == 503
    assert "ADMIN_API_KEY" in resp.json()["detail"]


def test_probe_executor_refuses_localhost(sample_profile):
    """Defense in depth: even injected Redis jobs cannot hit loopback."""
    import asyncio

    from src.probe_node.probe import ProbeExecutor

    executor = ProbeExecutor(playwright=object(), timeout_seconds=5)
    executor.resolve_dns = False

    result = asyncio.run(
        executor.execute("http://127.0.0.1/", sample_profile, job_id="t1")
    )
    assert result.success is False
    assert result.response_type == "error"
