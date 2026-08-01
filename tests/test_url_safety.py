"""Tests for probe URL SSRF hardening and domain matching."""

from __future__ import annotations

import ipaddress
from unittest.mock import patch

import pytest

from src.shared.url_safety import (
    UnsafeProbeURLError,
    assert_url_matches_domain,
    is_safe_probe_url,
    validate_probe_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "https://127.0.0.1:8443/admin",
        "http://localhost/get",
        "http://LOCALHOST/get",
        "http://[::1]/",
        "http://0.0.0.0/",
        "http://10.0.0.5/internal",
        "http://192.168.1.10/",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/",
        "http://something.local/",
        "http://db.internal/health",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "not-a-url",
    ],
)
def test_blocks_ssrf_literals_and_local_hosts(url: str):
    with pytest.raises(UnsafeProbeURLError):
        validate_probe_url(url, resolve_dns=False)


@pytest.mark.parametrize(
    "url",
    [
        "https://httpbin.org/get",
        "http://example.com/",
        "https://shop.example.com/path?q=1",
    ],
)
def test_allows_public_hostnames_without_dns(url: str):
    assert validate_probe_url(url, resolve_dns=False) == url


def test_dns_rebinding_blocked_when_resolves_private():
    private = {ipaddress.ip_address("10.1.2.3")}
    with patch("src.shared.url_safety.resolve_host_ips", return_value=private):
        with pytest.raises(UnsafeProbeURLError, match="blocked address"):
            validate_probe_url("https://evil.example/path", resolve_dns=True)


def test_dns_public_resolution_allowed():
    public = {ipaddress.ip_address("93.184.216.34")}
    with patch("src.shared.url_safety.resolve_host_ips", return_value=public):
        assert (
            validate_probe_url("https://example.com/", resolve_dns=True)
            == "https://example.com/"
        )


def test_unresolved_fails_closed_by_default():
    with patch("src.shared.url_safety.resolve_host_ips", return_value=set()):
        with pytest.raises(UnsafeProbeURLError, match="could not be resolved"):
            validate_probe_url("https://no-such-host.invalid/", resolve_dns=True)


def test_unresolved_can_be_allowed_for_registration():
    with patch("src.shared.url_safety.resolve_host_ips", return_value=set()):
        assert (
            validate_probe_url(
                "https://no-such-host.invalid/",
                resolve_dns=True,
                allow_unresolved=True,
            )
            == "https://no-such-host.invalid/"
        )


def test_is_safe_probe_url_helper():
    assert is_safe_probe_url("https://example.com", resolve_dns=False) is True
    assert is_safe_probe_url("http://127.0.0.1", resolve_dns=False) is False


def test_assert_url_matches_domain_ok():
    assert_url_matches_domain("https://shop.example.com/a", "example.com")
    assert_url_matches_domain("https://example.com/a", "example.com")
    assert_url_matches_domain("https://www.example.com/a", "example.com")


def test_assert_url_matches_domain_rejects_mismatch():
    with pytest.raises(UnsafeProbeURLError, match="does not match"):
        assert_url_matches_domain(
            "http://169.254.169.254/latest/meta-data/",
            "shop.example",
        )
