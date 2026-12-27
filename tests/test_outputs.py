# SPDX-License-Identifier: MIT
"""Top-level Harbor verification aggregator covering Pillars 1-4 (M1-M4)."""

from __future__ import annotations

from test_pillar1_baseline_tracing import (
    test_m1_seed_and_baseline_tenant_api_work,
    test_m2_deterministic_pii_and_token_redaction,
    test_m2_tenant_isolated_trace_propagation,
)
from test_pillar2_metrics_slo import (
    test_m3_exact_decimal_slo_error_budgets_and_report,
    test_m3_prometheus_metrics_bounded_cardinality,
)
from test_pillar3_alerts_neighbors import (
    test_m4_noisy_neighbor_latency_attribution,
    test_m4_virtual_clock_slo_burn_and_silent_drift_alerts,
)
from test_pillar4_triage_parity_overhead import (
    test_m4_tenant_api_v1_parity_and_overhead_under_5_pct,
    test_m4_trace_triage_and_slo_cli_end_to_end,
)

__all__ = [
    "test_m1_seed_and_baseline_tenant_api_work",
    "test_m2_tenant_isolated_trace_propagation",
    "test_m2_deterministic_pii_and_token_redaction",
    "test_m3_prometheus_metrics_bounded_cardinality",
    "test_m3_exact_decimal_slo_error_budgets_and_report",
    "test_m4_virtual_clock_slo_burn_and_silent_drift_alerts",
    "test_m4_noisy_neighbor_latency_attribution",
    "test_m4_trace_triage_and_slo_cli_end_to_end",
    "test_m4_tenant_api_v1_parity_and_overhead_under_5_pct",
]
