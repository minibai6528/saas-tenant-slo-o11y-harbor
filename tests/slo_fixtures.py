# SPDX-License-Identifier: MIT
"""Deterministic VirtualClock SLO window fixtures and in-memory ReplayDB for overhead tests."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from app.clock import VirtualClock


def build_virtual_slo_windows(
    window_specs: list[dict[str, Any]],
    *,
    start_iso: str = "2026-05-01T00:00:00+00:00",
    window_seconds: int = 300,
) -> list[dict[str, Any]]:
    """Synthesize VirtualClock root spans across deterministic tumbling windows."""
    clk = VirtualClock(start_iso)
    events: list[dict[str, Any]] = []
    seq = 0
    for w_idx, spec in enumerate(window_specs):
        total = int(spec.get("total", 100))
        errors = int(spec.get("errors", 0))
        base_ms = float(spec.get("base_ms", 45.0))
        high_ms = float(spec.get("high_ms", base_ms + 6.0))
        high_count = int(spec.get("high_count", max(1, total // 10)))
        win_start = clk.now()
        step = max(0.5, (window_seconds - 5) / max(1, total))
        for i in range(total):
            seq += 1
            ts = (win_start + timedelta(seconds=round(i * step, 2))).isoformat()
            is_err = i < errors
            lat = high_ms if i >= total - high_count else base_ms + (i % 5) * 0.5
            events.append(
                {
                    "timestamp": ts,
                    "trace_id": f"{seq:032x}",
                    "span_id": f"{seq:016x}",
                    "parent_span_id": None,
                    "tenant_id": spec.get("tenant_id", "tenant_001"),
                    "shard_id": spec.get("shard_id", "shard-01"),
                    "tier": spec.get("tier", "growth"),
                    "route": "/v1/workspaces/query",
                    "stage": "gateway_ingress",
                    "status": "error" if is_err else "ok",
                    "status_code": 500 if is_err else 200,
                    "duration_ms": round(lat, 2),
                    "latency_ms": round(lat, 2),
                    "queue_wait_ms": 5.0,
                    "db_duration_ms": round(max(1.0, lat - 8.5), 2),
                    "attributes": {},
                }
            )
        clk.advance(window_seconds)
    return events


def build_noisy_neighbor_stream(
    *,
    start_iso: str = "2026-06-01T00:00:00+00:00",
    culprit_shard: str = "shard-03",
    culprit_tenant: str = "tenant_013",
    quiet_shard: str = "shard-01",
) -> list[dict[str, Any]]:
    """Build synthetic multi-shard stream with one noisy neighbor and one quiet shard."""
    clk = VirtualClock(start_iso)
    events: list[dict[str, Any]] = []
    victims = ["tenant_003", "tenant_008", "tenant_018"]
    quiet_tenants = ["tenant_001", "tenant_006", "tenant_011"]
    seq = 0

    for win in range(6):
        win_start = clk.now()
        busy = win in {3, 4}
        for i in range(40):
            seq += 1
            ts = (win_start + timedelta(seconds=i * 5)).isoformat()
            if busy and i < 24:
                tid = culprit_tenant
                q_ms = 45.0
            else:
                tid = victims[i % len(victims)] if busy else ([culprit_tenant, *victims][i % 4])
                q_ms = 165.0 if busy else 6.0 + (i % 3)
            events.append(
                {
                    "timestamp": ts,
                    "tenant_id": tid,
                    "shard_id": culprit_shard,
                    "tier": "growth",
                    "route": "/v1/reports/export",
                    "stage": "gateway_ingress",
                    "status": "ok",
                    "status_code": 200,
                    "duration_ms": q_ms + 30.0,
                    "queue_wait_ms": q_ms,
                    "db_duration_ms": 25.0,
                }
            )
        for i in range(30):
            seq += 1
            ts = (win_start + timedelta(seconds=i * 6)).isoformat()
            tid = quiet_tenants[i % len(quiet_tenants)]
            q_ms = 5.0 + (i % 4)
            events.append(
                {
                    "timestamp": ts,
                    "tenant_id": tid,
                    "shard_id": quiet_shard,
                    "tier": "enterprise",
                    "route": "/v1/workspaces/query",
                    "stage": "gateway_ingress",
                    "status": "ok",
                    "status_code": 200,
                    "duration_ms": q_ms + 22.0,
                    "queue_wait_ms": q_ms,
                    "db_duration_ms": 18.0,
                }
            )
        clk.advance(300)
    return events


class _ReplayCursor:
    def __init__(self, tenants: dict[str, tuple[Any, ...]], usage: dict[tuple[str, str], int]):
        self._tenants = tenants
        self._usage = usage
        self._result: tuple[Any, ...] | None = None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        if "FROM tenants WHERE tenant_id" in sql:
            self._result = self._tenants.get(str(params[0]))
        elif "INSERT INTO quota_usage" in sql:
            key = (str(params[0]), str(params[1]))
            self._usage[key] = self._usage.get(key, 0) + 1
            self._result = (self._usage[key],)
        else:
            self._result = None

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._result

    def close(self) -> None:
        return None


class ReplayDB:
    """Zero-jitter in-memory DB double matching WorkloadEngine SQL queries for overhead checks."""

    def __init__(self, tenants: dict[str, tuple[Any, ...]]) -> None:
        self._tenants = dict(tenants)
        self._usage: dict[tuple[str, str], int] = {}

    def reset_usage(self) -> None:
        self._usage.clear()

    @contextmanager
    def cursor(self, *, commit: bool = True) -> Any:
        del commit
        cur = _ReplayCursor(self._tenants, self._usage)
        try:
            yield cur
        finally:
            cur.close()
