"""
Probe URL safety checks (SSRF hardening).

Probe nodes fetch arbitrary URLs from the job queue / target registry.
Without validation, an attacker who can register a target (or inject a
Redis job) could force the fleet to hit internal services:

  - http://127.0.0.1:...
  - http://169.254.169.254/latest/meta-data/   (cloud IMDS)
  - http://10.0.0.1/...                        (RFC1918)

This module is the single gate used by:
  - admin target registration
  - probe scheduler job dispatch
  - probe node execution
"""

from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Iterable, Optional, Sequence, Set
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https"})

# Hostnames that must never be probed, even before DNS.
BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata",
        "metadata.google.internal",
        "metadata.google",
    }
)


class UnsafeProbeURLError(ValueError):
    """Raised when a URL is not safe to probe."""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if the IP must not be probed (private / special-use)."""
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _hostname_looks_local(hostname: str) -> bool:
    host = hostname.strip(".").lower()
    if not host:
        return True
    if host in BLOCKED_HOSTNAMES:
        return True
    if host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        return True
    return False


def _parse_literal_ip(hostname: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse hostname as IP literal, including [IPv6] bracket form."""
    candidate = hostname.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def resolve_host_ips(hostname: str) -> Set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """
    Resolve hostname to IP addresses.

    Returns an empty set if DNS fails (caller decides policy).
    """
    ips: Set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    try:
        for family, _, _, _, sockaddr in socket.getaddrinfo(
            hostname, None, type=socket.SOCK_STREAM
        ):
            addr = sockaddr[0]
            try:
                ips.add(ipaddress.ip_address(addr))
            except ValueError:
                continue
    except socket.gaierror as e:
        logger.debug("DNS resolution failed for %s: %s", hostname, e)
    return ips


def validate_probe_url(
    url: str,
    *,
    allowed_schemes: Sequence[str] = ("http", "https"),
    resolve_dns: bool = True,
    allow_unresolved: bool = False,
) -> str:
    """
    Validate that ``url`` is safe for the probe fleet to fetch.

    Returns the stripped URL on success.
    Raises ``UnsafeProbeURLError`` on rejection.
    """
    if not url or not str(url).strip():
        raise UnsafeProbeURLError("Probe URL is empty")

    cleaned = str(url).strip()
    parsed = urlparse(cleaned)

    scheme = (parsed.scheme or "").lower()
    if scheme not in {s.lower() for s in allowed_schemes}:
        raise UnsafeProbeURLError(
            f"Probe URL scheme '{scheme or '(none)'}' is not allowed "
            f"(allowed: {', '.join(allowed_schemes)})"
        )

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeProbeURLError("Probe URL is missing a hostname")

    if _hostname_looks_local(hostname):
        raise UnsafeProbeURLError(f"Probe hostname '{hostname}' is blocked (local/metadata)")

    literal = _parse_literal_ip(hostname)
    if literal is not None:
        if _is_blocked_ip(literal):
            raise UnsafeProbeURLError(
                f"Probe URL points to a blocked IP address: {literal}"
            )
        return cleaned

    if not resolve_dns:
        return cleaned

    resolved = resolve_host_ips(hostname)
    if not resolved:
        if allow_unresolved:
            logger.warning(
                "DNS did not resolve %s; allowing because allow_unresolved=True",
                hostname,
            )
            return cleaned
        raise UnsafeProbeURLError(
            f"Probe hostname '{hostname}' could not be resolved for SSRF checks"
        )

    blocked = [str(ip) for ip in resolved if _is_blocked_ip(ip)]
    if blocked:
        raise UnsafeProbeURLError(
            f"Probe hostname '{hostname}' resolves to blocked address(es): "
            f"{', '.join(blocked)}"
        )

    return cleaned


def assert_url_matches_domain(url: str, domain: str) -> None:
    """
    Ensure the URL host matches the registered domain (or a subdomain).

    Prevents: domain=shop.example + url=http://169.254.169.254/...
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().strip(".")
    expected = domain.lower().strip(".")

    if not host or not expected:
        raise UnsafeProbeURLError("Domain/URL host mismatch: empty host or domain")

    # Strip www. for comparison convenience
    host_cmp = host[4:] if host.startswith("www.") else host
    expected_cmp = expected[4:] if expected.startswith("www.") else expected

    if host_cmp == expected_cmp or host_cmp.endswith("." + expected_cmp):
        return

    raise UnsafeProbeURLError(
        f"URL host '{host}' does not match registered domain '{domain}'"
    )


def is_safe_probe_url(url: str, **kwargs) -> bool:
    """Boolean helper for callers that prefer not to catch exceptions."""
    try:
        validate_probe_url(url, **kwargs)
        return True
    except UnsafeProbeURLError:
        return False


def filter_safe_urls(urls: Iterable[str], **kwargs) -> list[str]:
    """Return only URLs that pass SSRF validation."""
    safe: list[str] = []
    for url in urls:
        try:
            safe.append(validate_probe_url(url, **kwargs))
        except UnsafeProbeURLError as e:
            logger.warning("Dropping unsafe probe URL %s: %s", url, e)
    return safe
