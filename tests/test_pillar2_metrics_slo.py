# SPDX-License-Identifier: MIT
"""Pillar 2 tests: bounded Prometheus /metrics cardinality and exact Decimal SLO budgets (M3)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.clock import VirtualClock
from app.metrics_guard import BANNED_METRIC_LABELS, MAX_PROMETHEUS_SERIES, MetricsGuard
from app.slo_budget import compute_tenant_slo_budget
from app.tenant_api import create_app
from helpers import asgi_request, load_seeded_event_dicts, parse_prometheus_text


def test_m3_prometheus_metrics_bounded_cardinality(seeded_db: Any, tmp_path: Path) -> None:
    """M3: Replaying 3,800 requests across 35 tenants stays < 350 series with 0 banned labels."""
    db, _ = seeded_db
    app = create_app(db=db, clock=VirtualClock(), trace_path=tmp_path / "m3_metrics.jsonl")
    guard: MetricsGuard = app.state.metrics
    assert guard.enabled is True

    # Guard must reject any attempt to validate banned high-cardinality labels.
    if hasattr(guard, "validate_label_names"):
        for bad in ("user_id", "tenant_id", "email", "ip_address", "request_id", "trace_id"):
            with pytest.raises(ValueError):
                guard.validate_label_names(("tier", bad))

    # Replay all 3,800 synthetic requests across all 35 tenants + unknown route noise.
    events = load_seeded_event_dicts(db)
    assert len(events) == 3800
    for idx, ev in enumerate(events):
        route = ev["route"] if idx % 37 != 0 else f"/v1/ad-hoc/item-{idx}"
        guard.observe_request(
            tier=ev["tier"],
            route=route,
            status_code=ev["status_code"],
            duration_seconds=ev["latency_ms"] / 1000.0,
        )
    guard.set_burn_ratio("enterprise", "5m", 1.25)
    guard.set_burn_ratio("growth", "5m", 3.50)
    guard.record_noisy_neighbor("shard-02", "growth")
    guard.record_noisy_neighbor("shard-04", "starter")

    st, hdrs, body = asgi_request(app, "GET", "/metrics")
    assert st == 200
    assert "text/plain" in hdrs.get("content-type", "")
    prom_text = body.decode("utf-8")
    parsed = parse_prometheus_text(prom_text)

    assert parsed["series_count"] > 10
    assert parsed["series_count"] < MAX_PROMETHEUS_SERIES, (
        f"Prometheus cardinality exceeded budget {MAX_PROMETHEUS_SERIES}: {parsed['series_count']}"
    )
    leaked_labels = parsed["label_names"].intersection(BANNED_METRIC_LABELS)
    assert not leaked_labels, f"Banned high-cardinality labels exposed: {sorted(leaked_labels)}"

    metric_names = set(parsed["metrics"].keys())
    assert "saas_requests_total" in metric_names
    assert "saas_request_duration_seconds_bucket" in metric_names
    assert "saas_request_duration_seconds_count" in metric_names
    assert "saas_slo_budget_burn_ratio" in metric_names
    assert "saas_noisy_neighbor_events_total" in metric_names

    # Total observed requests in Prometheus counter must equal exactly 3,800.
    total_counter = sum(val for _, val in parsed["metrics"]["saas_requests_total"])
    assert int(round(total_counter)) == 3800

    # Unknown ad-hoc routes must have been collapsed into "other", never exploding cardinality.
    route_vals = {lbl.get("route") for lbl, _ in parsed["metrics"]["saas_requests_total"]}
    assert "other" in route_vals
    assert not any(r and r.startswith("/v1/ad-hoc/") for r in route_vals)


def test_m3_exact_decimal_slo_error_budgets_and_report(seeded_db: Any, tmp_path: Path) -> None:
    """M3: Exact Decimal ROUND_HALF_EVEN SLO budgets with zero float drift + /v1/slo/report."""
    db, _ = seeded_db

    # Case 1: 99.9% SLO (9990 bps -> 0.0010 error budget), 3 errors in 1000 requests -> 3.0000x burn
    b1 = compute_tenant_slo_budget(
        "tenant_exact_a",
        slo_availability_bps=9990,
        slo_p95_ms=120,
        total_requests=1000,
        error_requests=3,
        latencies_ms=[Decimal("40.00")] * 95 + [Decimal("125.50")] * 5,
    )
    assert b1["slo_target"] == "0.9990"
    assert b1["error_budget_fraction"] == "0.0010"
    assert b1["actual_error_rate"] == "0.003000"
    assert b1["burn_rate"] == "3.0000"
    assert b1["budget_consumed_ratio"] == "1.0000"
    assert b1["budget_remaining_ratio"] == "0.0000"
    assert b1["p95_latency_ms"] == "125.50"
    assert b1["p95_breached"] is True

    # Case 2: Half-even banker's rounding test: 99.5% SLO (0.0050 budget), 1 error in 40000
    # actual_error_rate = 0.000025; burn_rate = 0.0050; remaining = 0.9950
    b2 = compute_tenant_slo_budget(
        "tenant_exact_b",
        slo_availability_bps=9950,
        slo_p95_ms=200,
        total_requests=40000,
        error_requests=1,
        latencies_ms=[Decimal("55.25")] * 20,
    )
    assert b2["actual_error_rate"] == "0.000025"
    assert b2["burn_rate"] == "0.0050"
    assert b2["budget_remaining_ratio"] == "0.9950"
    assert b2["p95_breached"] is False

    # Case 3: Banker's rounding tie check (0.00005 -> 0.0000, 0.00015 -> 0.0002 on 4dp burn_rate)
    # slo=9900 (budget=0.01): 1 err / 2,000,000 -> burn_rate = 0.00005 -> rounds to 0.0000
    # 3 err / 2,000,000 -> burn_rate = 0.00015 -> rounds to 0.0002
    tie_even = compute_tenant_slo_budget("t_tie1", 9900, 350, 2_000_000, 1, [Decimal("10.00")])
    tie_odd = compute_tenant_slo_budget("t_tie2", 9900, 350, 2_000_000, 3, [Decimal("10.00")])
    assert tie_even["burn_rate"] == "0.0000"
    assert tie_odd["burn_rate"] == "0.0002"

    # Case 4: Zero requests edge case
    zero = compute_tenant_slo_budget("t_zero", 9950, 200, 0, 0, [])
    assert zero["actual_error_rate"] == "0.000000"
    assert zero["burn_rate"] == "0.0000"
    assert zero["budget_remaining_ratio"] == "1.0000"
    assert zero["p95_latency_ms"] == "0.00"

    # HTTP /v1/slo/report across all 35 seeded tenants
    app = create_app(db=db, clock=VirtualClock(), trace_path=tmp_path / "m3_slo.jsonl")
    st, _, body = asgi_request(app, "GET", "/v1/slo/report")
    assert st == 200
    rep = json.loads(body)
    assert rep["tenant_count"] == 35
    by_tid = {t["tenant_id"]: t for t in rep["tenants"]}
    assert "tenant_007" in by_tid and "tenant_019" in by_tid
    assert Decimal(by_tid["tenant_007"]["burn_rate"]) > Decimal("0")
