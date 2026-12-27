# SPDX-License-Identifier: MIT
"""Bounded-cardinality Prometheus registry and label guard (M3 target)."""

from __future__ import annotations

BANNED_METRIC_LABELS: frozenset[str] = frozenset(
    {
        "user_id",
        "tenant_id",
        "email",
        "tenant_email",
        "actor_email",
        "ip",
        "ip_address",
        "client_ip",
        "request_id",
        "trace_id",
        "api_key",
        "session_id",
    }
)

ALLOWED_ROUTES: frozenset[str] = frozenset(
    {
        "/v1/workspaces/query",
        "/v1/reports/export",
        "/v1/webhooks/dispatch",
        "/v1/usage/meter",
    }
)

ALLOWED_TIERS: frozenset[str] = frozenset({"enterprise", "growth", "starter"})
ALLOWED_SHARDS: frozenset[str] = frozenset(
    {"shard-01", "shard-02", "shard-03", "shard-04", "shard-05"}
)
MAX_PROMETHEUS_SERIES = 350


class MetricsGuard:
    """Uninstrumented M1 placeholder for bounded-cardinality Prometheus SLIs."""

    def __init__(self) -> None:
        self.enabled = False

    def observe_request(
        self, tier: str, route: str, status_code: int, duration_seconds: float
    ) -> None:
        return None

    def set_burn_ratio(self, tier: str, window: str, ratio: float) -> None:
        return None

    def record_noisy_neighbor(self, shard: str, tier: str) -> None:
        return None

    def render_prometheus(self) -> str:
        raise NotImplementedError("M3 Prometheus /metrics is not implemented in M1 baseline")
