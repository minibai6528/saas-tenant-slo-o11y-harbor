# SPDX-License-Identifier: MIT
"""Pillar 3 tests: VirtualClock SLO alerts and shared-shard noisy-neighbor attribution (M4)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.neighbor_profiler import attribute_noisy_neighbors
from app.slo_budget import evaluate_slo_windows
from helpers import load_seeded_event_dicts
from slo_fixtures import build_noisy_neighbor_stream, build_virtual_slo_windows


def test_m4_virtual_clock_slo_burn_and_silent_drift_alerts() -> None:
    """M4: Fast/slow burn + >3-sigma silent drift fire accurately with 0 false positives."""
    # 1) Healthy steady-state 10 windows -> strictly ZERO false-positive alerts.
    healthy_specs = [
        {"total": 100, "errors": 0, "base_ms": 48.0 + (i % 3), "high_ms": 62.0 + (i % 4)}
        for i in range(10)
    ]
    healthy_rep = evaluate_slo_windows(
        build_virtual_slo_windows(healthy_specs, start_iso="2026-05-01T00:00:00+00:00")
    )
    assert healthy_rep["window_count"] == 10
    assert healthy_rep["alerts"] == [], f"False-positive alerts on steady state: {healthy_rep}"

    # 2) Fast burn critical (99.5% SLO => 0.005 budget; 8/100 errors = 0.08 => 16.0x >= 14.4x).
    fast_specs = [{"total": 100, "errors": 0, "base_ms": 50.0, "high_ms": 65.0} for _ in range(3)]
    fast_specs.append({"total": 100, "errors": 8, "base_ms": 50.0, "high_ms": 70.0})
    fast_rep = evaluate_slo_windows(build_virtual_slo_windows(fast_specs))
    fast_types = {a["alert_type"] for a in fast_rep["alerts"]}
    assert "fast_burn_critical" in fast_types
    fb = next(a for a in fast_rep["alerts"] if a["alert_type"] == "fast_burn_critical")
    assert fb["severity"] == "critical"
    assert fb["window_index"] == 3

    # 3) Slow burn warning across 2 consecutive windows (4/100 = 0.04 => 8.0x in [6.0, 14.4)).
    slow_specs = [
        {"total": 100, "errors": 0, "base_ms": 45.0, "high_ms": 60.0},
        {"total": 100, "errors": 4, "base_ms": 45.0, "high_ms": 60.0},
        {"total": 100, "errors": 4, "base_ms": 45.0, "high_ms": 60.0},
    ]
    slow_rep = evaluate_slo_windows(build_virtual_slo_windows(slow_specs))
    slow_alerts = [a for a in slow_rep["alerts"] if a["alert_type"] == "slow_burn_warning"]
    assert len(slow_alerts) >= 1
    assert any(a["window_index"] == 2 for a in slow_alerts)

    # 4) >3-sigma silent latency drift + silent error drift after 7 healthy baseline windows.
    drift_specs = [
        {"total": 100, "errors": 0, "base_ms": 45.0 + (i % 2), "high_ms": 60.0 + (i % 3)}
        for i in range(7)
    ]
    # Window 7: latency drifts to 245ms (>200ms SLO and >>3 sigma above ~61ms) + 2% error drift.
    drift_specs.append({"total": 100, "errors": 2, "base_ms": 110.0, "high_ms": 245.0})
    drift_rep = evaluate_slo_windows(
        build_virtual_slo_windows(drift_specs, start_iso="2026-08-10T06:00:00+00:00")
    )
    drift_types = {a["alert_type"] for a in drift_rep["alerts"]}
    assert "silent_latency_drift" in drift_types
    assert "silent_error_drift" in drift_types
    assert "fast_burn_critical" not in drift_types


def test_m4_noisy_neighbor_latency_attribution(seeded_db: Any) -> None:
    """M4: Attributes noisy neighbors on seed=173081 & custom streams with 0 false attributions."""
    db, _ = seeded_db
    seeded_events = load_seeded_event_dicts(db)
    report = attribute_noisy_neighbors(seeded_events)

    assert report["attribution_count"] == 2, f"Expected 2 noisy shards, got: {report}"
    by_shard = {a["shard_id"]: a for a in report["attributions"]}
    assert set(by_shard.keys()) == {"shard-02", "shard-04"}

    # Quiet shards shard-01, shard-03, shard-05 must NOT appear.
    for quiet in ("shard-01", "shard-03", "shard-05"):
        assert quiet not in by_shard

    s2 = by_shard["shard-02"]
    assert s2["culprit_tenant_id"] == "tenant_007"
    assert Decimal(s2["contention_share"]) >= Decimal("0.4500")
    assert Decimal(s2["latency_inflation_ms"]) >= Decimal("50.00")
    assert "tenant_007" not in s2["victim_tenants"]
    assert len(s2["victim_tenants"]) >= 3

    s4 = by_shard["shard-04"]
    assert s4["culprit_tenant_id"] == "tenant_019"
    assert Decimal(s4["contention_share"]) >= Decimal("0.4500")
    assert Decimal(s4["latency_inflation_ms"]) >= Decimal("50.00")
    assert "tenant_019" not in s4["victim_tenants"]
    assert len(s4["victim_tenants"]) >= 3

    # Verify generalization on an independent synthetic stream with different shard & culprit.
    custom_stream = build_noisy_neighbor_stream(
        culprit_shard="shard-03", culprit_tenant="tenant_013", quiet_shard="shard-01"
    )
    custom_rep = attribute_noisy_neighbors(custom_stream)
    assert custom_rep["attribution_count"] == 1
    attr = custom_rep["attributions"][0]
    assert attr["shard_id"] == "shard-03"
    assert attr["culprit_tenant_id"] == "tenant_013"
    assert attr["episode_windows"] == [3, 4]
    assert Decimal(attr["contention_share"]) == Decimal("0.6000")

    # High traffic share WITHOUT victim queue inflation must yield 0 false attributions.
    benign_busy = [
        {**ev, "queue_wait_ms": 6.0, "duration_ms": 30.0}
        for ev in custom_stream
    ]
    benign_rep = attribute_noisy_neighbors(benign_busy)
    assert benign_rep["attribution_count"] == 0
