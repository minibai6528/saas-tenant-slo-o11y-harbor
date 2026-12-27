# SPDX-License-Identifier: MIT
"""Deterministic email, IP, and auth-token redaction module (M2 target)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "x-tenant-api-key",
        "api_key",
        "api_key_header",
        "auth_header",
        "cookie",
        "actor_email",
        "admin_email",
        "email",
        "client_ip",
        "ip",
        "ip_address",
    }
)


def hash_token(value: str) -> str:
    """Return deterministic sha256:<12hex> hash for sensitive values (implement in M2)."""
    raise NotImplementedError("M2 redaction hash_token is not implemented in M1 baseline")


def scrub_text(text: str) -> str:
    """Scrub raw emails, bearer/API tokens, and IPv4/IPv6 addresses (implement in M2)."""
    raise NotImplementedError("M2 redaction scrub_text is not implemented in M1 baseline")


def scrub_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively scrub structured log/span attributes (implement in M2)."""
    raise NotImplementedError("M2 redaction scrub_mapping is not implemented in M1 baseline")
