# SPDX-License-Identifier: MIT
"""Catalog of 24 AST-verified domain mutants spanning Pillars 1-4 (M2-M4)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MutantSpec:
    mutant_id: str
    module: str
    rel_path: str
    ast_category: str
    description: str
    old_snippet: str
    new_snippet: str
    pytest_expr: str


MUTANTS: tuple[MutantSpec, ...] = (
    # Pillar 1a: W3C traceparent & tenant isolation (6 mutants)
    MutantSpec(
        "M01", "trace_middleware", "app/trace_middleware.py", "boundary_zero_id",
        "Accept all-zero trace_id in parse_traceparent",
        "if trace_id == _ZERO_TRACE or span_id == _ZERO_SPAN:",
        "if span_id == _ZERO_SPAN:",
        "test_m2_tenant_isolated_trace_propagation",
    ),
    MutantSpec(
        "M02", "trace_middleware", "app/trace_middleware.py", "tenant_isolation_bypass",
        "Skip cross-tenant trace ownership rotation",
        "if owner is not None and owner != tenant_id:",
        "if False and owner is not None and owner != tenant_id:",
        "test_m2_tenant_isolated_trace_propagation",
    ),
    MutantSpec(
        "M03", "trace_middleware", "app/trace_middleware.py", "boolean_flag_flip",
        "Report trace_isolated=False after rotating cross-tenant trace",
        "trace_isolated=True,",
        "trace_isolated=False,",
        "test_m2_tenant_isolated_trace_propagation",
    ),
    MutantSpec(
        "M04", "trace_middleware", "app/trace_middleware.py", "span_parent_orphan",
        "Break db_workload parent_span_id linkage",
        '"parent_span_id": auth_span_id,',
        '"parent_span_id": "ffffffffffffffff",',
        "test_m2_tenant_isolated_trace_propagation",
    ),
    MutantSpec(
        "M05", "trace_middleware", "app/trace_middleware.py", "tenant_filter_drop",
        "Return all tenants spans from query_tenant_spans",
        'if item.get("tenant_id") == tenant_id:',
        "if True:",
        "test_m2_tenant_isolated_trace_propagation",
    ),
    MutantSpec(
        "M06", "tenant_api", "app/tenant_api.py", "header_drop",
        "Omit X-Trace-Isolation-Rotated header on cross-tenant trace rotation",
        'response.headers["X-Trace-Isolation-Rotated"] = "true"',
        "pass",
        "test_m2_tenant_isolated_trace_propagation",
    ),
    # Pillar 1b: Deterministic PII & auth-token redaction (6 mutants)
    MutantSpec(
        "M07", "log_scrubber", "app/log_scrubber.py", "case_normalization_drop",
        "Remove lowercase normalization in hash_token breaking determinism",
        "normalized = value.strip().lower()",
        "normalized = value.strip()",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    MutantSpec(
        "M08", "log_scrubber", "app/log_scrubber.py", "redaction_bypass_email",
        "Skip email regex substitution in scrub_text",
        "cleaned = _EMAIL_RE.sub(lambda m: hash_token(m.group(0)), cleaned)",
        "cleaned = cleaned",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    MutantSpec(
        "M09", "log_scrubber", "app/log_scrubber.py", "redaction_bypass_bearer",
        "Skip Bearer token substitution in scrub_text",
        'cleaned = _BEARER_RE.sub(lambda m: f"Bearer {hash_token(m.group(2))}", cleaned)',
        "cleaned = cleaned",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    MutantSpec(
        "M10", "log_scrubber", "app/log_scrubber.py", "redaction_bypass_api_key",
        "Skip saas_key/tnt_tok token substitution in scrub_text",
        "cleaned = _TOKEN_RE.sub(lambda m: hash_token(m.group(0)), cleaned)",
        "cleaned = cleaned",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    MutantSpec(
        "M11", "log_scrubber", "app/log_scrubber.py", "redaction_bypass_ipv4",
        "Skip IPv4 address redaction in scrub_text",
        "cleaned = _IPV4_RE.sub(lambda m: hash_token(m.group(0)), cleaned)",
        "cleaned = cleaned",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    MutantSpec(
        "M12", "log_scrubber", "app/log_scrubber.py", "redaction_bypass_ipv6",
        "Skip IPv6 address redaction in scrub_text",
        "cleaned = _IPV6_RE.sub(_replace_ipv6, cleaned)",
        "cleaned = cleaned",
        "test_m2_deterministic_pii_and_token_redaction",
    ),
    # Pillar 2: Bounded Prometheus cardinality & exact Decimal SLO budgets (6 mutants)
    MutantSpec(
        "M13", "metrics_guard", "app/metrics_guard.py", "guard_bypass",
        "Allow banned high-cardinality labels in validate_label_names",
        'raise ValueError(f"Banned high-cardinality Prometheus label(s): {banned}")',
        "return",
        "test_m3_prometheus_metrics_bounded_cardinality",
    ),
    MutantSpec(
        "M14", "metrics_guard", "app/metrics_guard.py", "cardinality_collapse_drop",
        "Do not collapse unknown ad-hoc routes to other",
        'return route if route in ALLOWED_ROUTES else "other"',
        "return route",
        "test_m3_prometheus_metrics_bounded_cardinality",
    ),
    MutantSpec(
        "M15", "metrics_guard", "app/metrics_guard.py", "counter_skip",
        "Skip incrementing saas_requests_total counter",
        "self._req_total.labels(tier=n_tier, route=n_route, status_class=s_class).inc()",
        "pass",
        "test_m3_prometheus_metrics_bounded_cardinality",
    ),
    MutantSpec(
        "M16", "slo_budget", "app/slo_budget.py", "rounding_mode_change",
        "Use ROUND_HALF_UP instead of ROUND_HALF_EVEN on burn_rate",
        "burn = raw_burn.quantize(Q_4, rounding=ROUND_HALF_EVEN)",
        'burn = raw_burn.quantize(Q_4, rounding="ROUND_HALF_UP")',
        "test_m3_exact_decimal_slo_error_budgets_and_report",
    ),
    MutantSpec(
        "M17", "slo_budget", "app/slo_budget.py", "clamp_remaining_drop",
        "Fail to clamp budget_remaining_ratio at 0.0000 when overspent",
        (
            'remaining = max(Decimal("0"), Decimal("1") - raw_burn)'
            ".quantize(Q_4, rounding=ROUND_HALF_EVEN)"
        ),
        'remaining = (Decimal("1") - raw_burn).quantize(Q_4, rounding=ROUND_HALF_EVEN)',
        "test_m3_exact_decimal_slo_error_budgets_and_report",
    ),
    MutantSpec(
        "M18", "slo_budget", "app/slo_budget.py", "p95_breach_invert",
        "Invert p95_breached comparison operator",
        "p95_breached = p95_val > Decimal(slo_p95_ms)",
        "p95_breached = p95_val < Decimal(slo_p95_ms)",
        "test_m3_exact_decimal_slo_error_budgets_and_report",
    ),
    # Pillar 3 & 4: VirtualClock alerts, noisy-neighbor attribution, triage CLI (6 mutants)
    MutantSpec(
        "M19", "slo_budget", "app/slo_budget.py", "fast_burn_threshold_shift",
        "Double fast_burn_threshold check so 16x burn fails to trigger critical alert",
        "if burn >= fast_burn_threshold:",
        "if burn >= fast_burn_threshold * Decimal('2'):",
        "test_m4_virtual_clock_slo_burn_and_silent_drift_alerts",
    ),
    MutantSpec(
        "M20", "slo_budget", "app/slo_budget.py", "slow_burn_disable",
        "Disable slow_burn_warning sustained check",
        "if prev_burn >= slow_burn_threshold or comb_burn >= slow_burn_threshold:",
        "if False:",
        "test_m4_virtual_clock_slo_burn_and_silent_drift_alerts",
    ),
    MutantSpec(
        "M21", "slo_budget", "app/slo_budget.py", "drift_sigma_noise_floor_zero",
        "Disable silent_latency_drift detection threshold",
        'if p95 > lat_lim and p95 > max(Decimal(slo_p95_ms), lat_mean * Decimal("1.5")):',
        "if False:",
        "test_m4_virtual_clock_slo_burn_and_silent_drift_alerts",
    ),
    MutantSpec(
        "M22", "neighbor_profiler", "app/neighbor_profiler.py", "inflation_gate_drop",
        "Drop queue_inflation_ms check causing false attributions on quiet shards",
        "if inflation < queue_inflation_ms:",
        "if False:",
        "test_m4_noisy_neighbor_latency_attribution",
    ),
    MutantSpec(
        "M23", "neighbor_profiler", "app/neighbor_profiler.py", "share_gate_invert",
        "Raise share threshold excessively so real culprits are missed",
        "if share < share_threshold:",
        'if share < Decimal("0.99"):',
        "test_m4_noisy_neighbor_latency_attribution",
    ),
    MutantSpec(
        "M24", "trace_triage", "tools/trace_triage.py", "cross_tenant_leak_ignore",
        "Ignore cross-tenant trace leaks in summarize_trace",
        (
            "cross_tenant_leak = len(tenant_ids) > 1 or (\n"
            "        expected_tenant_id is not None "
            "and any(tid != expected_tenant_id for tid in tenant_ids)\n"
            "    )"
        ),
        "cross_tenant_leak = False",
        "test_m4_trace_triage_and_slo_cli_end_to_end",
    ),
)
