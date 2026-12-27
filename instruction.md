# Multi-Tenant SaaS SLO Attribution & Redacted Observability Retrofit

## Background

You are operating an offline multi-tenant SaaS API backed by PostgreSQL 16 under `/workspace/environment/`. The service currently serves 35 tenants distributed across 5 shared database/worker shards (`shard-01` through `shard-05`) across three SLO tiers (`enterprise`, `growth`, `starter`) and handles synthetic multi-tenant request workloads (`POST /v1/requests/execute`, `GET /v1/tenants/{tenant_id}/summary`, `GET /v1/health`).

Right now the V1 service runs completely blind:
- Requests emit zero distributed traces and provide no tenant-isolated trace propagation or query API.
- Sensitive tenant fields (emails, IPv4/IPv6 client addresses, `Bearer` tokens, `saas_key_*` / `tnt_tok_*` tenant keys, and auth headers) have no structured redaction layer.
- There is no bounded-cardinality Prometheus `/metrics` endpoint and no exact `Decimal` per-tenant SLO error-budget calculation.
- Operators cannot run deterministic VirtualClock SLO burn-rate or silent-drift alerts, cannot attribute shared-shard noisy-neighbor latency spikes to the offending bursty tenant, and have no tenant-scoped trace triage CLI.

Your task is to retrofit all four coupled observability pillars across `/workspace/environment/` without breaking any V1 tenant API responses or violating latency and cardinality budgets.

## Workspace Map

- `environment/db/migrations/001_initial_schema.sql` and `environment/db/schema.sql`: PostgreSQL 16 schema (`schema_migrations`, `tenants`, `saas_requests`, `quota_usage`).
- `environment/fixtures/seed_synthetic.py`: Deterministic offline dataset generator (`DEFAULT_SEED = 173081`, 35 tenants, 3,800 requests).
- `environment/app/clock.py`: Monotonic `VirtualClock` (ignores wall-clock spoofing and rejects backward rewinds).
- `environment/app/db.py`: Pure-Python `pg8000` database client and migration applier.
- `environment/app/models.py`: Request, response, span, SLO, and attribution Pydantic schemas.
- `environment/app/workload_engine.py`: Frozen V1 tenant workload and quota engine. Do not alter its business outputs.
- `environment/app/log_scrubber.py`: Implement deterministic email, IP, and auth-token redaction.
- `environment/app/trace_middleware.py`: Implement W3C `traceparent` propagation, 4-stage JSONL spans, and strict tenant-scoped trace isolation.
- `environment/app/metrics_guard.py`: Implement bounded-cardinality Prometheus `/metrics` exposition and high-cardinality label guards.
- `environment/app/slo_budget.py`: Implement exact `Decimal` SLO error budgets plus VirtualClock multi-window burn-rate and silent-drift alerting.
- `environment/app/neighbor_profiler.py`: Implement shared-shard noisy-neighbor latency attribution.
- `environment/app/tenant_api.py`: Wire tracing, redaction, `/metrics`, `/v1/tenants/{tenant_id}/traces`, and `/v1/slo/report` into FastAPI while preserving 100% V1 parity.
- `environment/tools/trace_triage.py`: Implement tenant-scoped trace triage library and CLI.
- `environment/tools/slo_cli.py`: Implement VirtualClock SLO evaluation, noisy-neighbor attribution, and trace triage CLI.

## Requirements

### Pillar 1: Tenant-Isolated W3C Trace Propagation & Deterministic Redaction

1. **`environment/app/log_scrubber.py`**:
   - Implement `hash_token(value: str) -> str`: normalize via `value.strip().lower()`, compute SHA-256, and return `f"sha256:{digest[:12]}"`.
   - Implement `scrub_text(text: str) -> str`: deterministically replace every:
     - email address (`user@domain.tld`) with `hash_token(email)`,
     - `Bearer <token>` header fragment with `f"Bearer {hash_token(token)}"`,
     - tenant API/auth token matching `(?:saas_key|tnt_tok)_[A-Za-z0-9_\-]{8,}` with `hash_token(token)`,
     - IPv4 address with `hash_token(ip)`,
     - valid IPv6 address (validated via `ipaddress.IPv6Address` so ISO-8601 timestamps remain untouched) with `hash_token(ip)`.
   - Implement `scrub_mapping(data: Mapping[str, Any]) -> dict[str, Any]`: recursively scrub nested dicts, lists, and strings. For any key whose lowercased name is in `SENSITIVE_KEYS` (`authorization`, `x-tenant-api-key`, `api_key`, `api_key_header`, `auth_header`, `cookie`, `actor_email`, `admin_email`, `email`, `client_ip`, `ip`, `ip_address`), replace any non-empty scalar string value with `hash_token(value)` (or preserve `Bearer <hash>` for `Bearer ` headers).

2. **`environment/app/trace_middleware.py`**:
   - Implement `parse_traceparent(header: str | None) -> tuple[str, str] | None`: strictly parse W3C `00-<32 lower-hex trace_id>-<16 lower-hex span_id>-<2 lower-hex flags>`, rejecting all-zero `trace_id` or `span_id` and invalid headers (returning `None`).
   - Implement `format_traceparent(trace_id: str, span_id: str, flags: str = "01") -> str`.
   - Implement `TraceMiddleware`:
     - Enforce **strict tenant-scoped trace isolation**: maintain an ownership map `trace_id -> tenant_id`. When a request arrives for `tenant_id` with a valid incoming `traceparent`:
       - If `trace_id` is unclaimed or already owned by the same `tenant_id`, adopt `trace_id` (and incoming `parent_span_id`) with `trace_isolated = False`.
       - If `trace_id` is already owned by a **different** tenant, DO NOT adopt it. Mint a fresh 32-hex `trace_id`, bind it to the current `tenant_id`, clear `parent_span_id = None`, and set `trace_isolated = True`.
     - Emit exactly 4 linked JSONL span records per `POST /v1/requests/execute` call to `trace_path` (`SAAS_TRACE_JSONL_PATH`), forming a valid rooted tree with stages:
       1. `gateway_ingress` (root span, `parent_span_id` = external parent or `None`)
       2. `tenant_auth` (`parent_span_id` = `gateway_ingress.span_id`)
       3. `db_workload` (`parent_span_id` = `tenant_auth.span_id`)
       4. `response_emit` (`parent_span_id` = `gateway_ingress.span_id` or `db_workload.span_id`)
     - Each JSONL span object must include: `timestamp` (VirtualClock ISO-8601), `trace_id`, `span_id`, `parent_span_id`, `tenant_id`, `shard_id`, `tier`, `route`, `stage`, `status` (`"ok"` or `"error"`), `duration_ms`, `queue_wait_ms`, `db_duration_ms`, `status_code`, `trace_isolated`, and `attributes` (completely scrubbed via `scrub_mapping`).
     - Support fault simulation via header `X-Tenant-Fault-Mode`:
       - `db_slow_ms:<N>` adds `<N>` ms to `db_workload` duration.
       - `db_error` marks `db_workload` span `status="error"` with `error_code="db_error"` and scrubbed error attributes.
     - Implement `query_tenant_spans(tenant_id: str) -> list[dict[str, Any]]` returning ONLY spans belonging to `tenant_id` (zero cross-tenant spans).
   - Wire `POST /v1/requests/execute` in `tenant_api.py` to return response header `traceparent` (`00-<trace_id>-<root_span_id>-01`), set response header `X-Trace-Isolation-Rotated: true` whenever `trace_isolated=True`, and populate `trace_id` and `trace_isolated` on `TenantExecuteResponse`.
   - Wire `GET /v1/tenants/{tenant_id}/traces` to return HTTP 200 `{"tenant_id": tenant_id, "span_count": len(spans), "spans": spans}` with zero cross-tenant spans and zero raw PII/tokens.

### Pillar 2: Bounded-Cardinality Prometheus `/metrics` & Exact Decimal SLO Budgets

3. **`environment/app/metrics_guard.py`**:
   - Export `BANNED_METRIC_LABELS` containing at minimum `{"user_id", "tenant_id", "email", "tenant_email", "actor_email", "ip", "ip_address", "client_ip", "request_id", "trace_id", "api_key", "session_id"}`.
   - Implement `MetricsGuard` backed by an isolated `prometheus_client.CollectorRegistry` (do not pollute the process global registry).
   - Validate label names on metric registration so attempting to register any banned label raises `ValueError`.
   - Collapse unbounded route/tier/shard values into bounded allowlists (`ALLOWED_ROUTES` + `"other"`, `ALLOWED_TIERS` + `"unknown"`, `ALLOWED_SHARDS` + `"other"`).
   - Expose at minimum these Prometheus metrics on `GET /metrics` (HTTP 200, `text/plain; version=0.0.4; charset=utf-8`):
     - `saas_request_duration_seconds` (`Histogram`, labels `("tier", "route", "status_class")`, compact buckets keeping total series bounded)
     - `saas_requests_total` (`Counter`, labels `("tier", "route", "status_class")`)
     - `saas_slo_budget_burn_ratio` (`Gauge`, labels `("tier", "window")`)
     - `saas_noisy_neighbor_events_total` (`Counter`, labels `("shard", "tier")`)
   - Replaying all 3,800 synthetic requests across all 35 tenants must keep total exported Prometheus time series strictly under `350` with ZERO banned labels.

4. **`environment/app/slo_budget.py` (Exact Decimal Budget Calculation)**:
   - Implement `compute_tenant_slo_budget(tenant_id, slo_availability_bps, slo_p95_ms, total_requests, error_requests, latencies_ms) -> dict[str, Any]` using exact `decimal.Decimal` arithmetic (`ROUND_HALF_EVEN`) with zero float drift:
     - `slo_target = Decimal(slo_availability_bps) / Decimal(10000)` (e.g., `9990 -> "0.9990"`).
     - `error_budget_fraction = Decimal("1") - slo_target` (e.g., `"0.0010"`).
     - `actual_error_rate = Decimal(error_requests) / Decimal(total_requests)` quantized to 6 decimal places (`"0.000000"` when `total_requests == 0`).
     - `burn_rate = actual_error_rate / error_budget_fraction` quantized to 4 decimal places (`ROUND_HALF_EVEN`).
     - `budget_consumed_ratio = min(Decimal("1"), burn_rate)` quantized to 4 decimal places.
     - `budget_remaining_ratio = max(Decimal("0"), Decimal("1") - burn_rate)` quantized to 4 decimal places.
     - `p95_latency_ms` computed as exact `Decimal` quantized to 2 decimal places (`"0.00"` when empty), plus `p95_breached: bool` (`p95_latency_ms > Decimal(slo_p95_ms)`).
   - Wire `GET /v1/slo/report` in `tenant_api.py` to return per-tenant exact Decimal SLO statuses for all active tenants in PostgreSQL.

### Pillar 3: VirtualClock SLO Burn-Rate / Silent-Drift Alerts & Noisy-Neighbor Attribution

5. **`environment/app/slo_budget.py` (VirtualClock Window Alerting)**:
   - Implement `evaluate_slo_windows(events, *, window_seconds=300, slo_availability_bps=9950, slo_p95_ms=200, fast_burn_threshold=Decimal("14.4"), slow_burn_threshold=Decimal("6.0"), drift_sigma=Decimal("3.0"), min_baseline_windows=6) -> dict[str, Any]`.
   - Use ONLY timestamps inside `events` (`timestamp` or `occurred_at`). Do NOT call `datetime.now()`, `datetime.utcnow()`, or `time.time()`.
   - Partition events into `window_seconds` tumbling windows anchored at the minimum event timestamp (deduplicating multi-stage spans by taking root `gateway_ingress` spans when span records are passed, or accepting flat request event dicts directly).
   - Emit structured alert dicts (`alert_type`, `severity`, `window_index`, `window_start`, `observed_value`, `threshold`, `details`) for:
     - `fast_burn_critical`: window `burn_rate >= fast_burn_threshold` (`severity="critical"`).
     - `slow_burn_warning`: `slow_burn_threshold <= burn_rate < fast_burn_threshold` when either the previous window also had `burn_rate >= slow_burn_threshold` or the combined 2-window rolling burn rate is `>= slow_burn_threshold` (`severity="warning"`).
     - `silent_latency_drift`: once at least `min_baseline_windows` prior healthy windows exist, fires (`severity="warning"`) when current window p95 latency exceeds `baseline_mean + drift_sigma * max(baseline_stdev, Decimal("5.0"))` AND exceeds `max(Decimal(slo_p95_ms), baseline_mean * Decimal("1.5"))`.
     - `silent_error_drift`: once at least `min_baseline_windows` prior healthy windows exist, fires (`severity="warning"`) when current window error rate exceeds `baseline_mean + drift_sigma * max(baseline_stdev, Decimal("0.002"))` AND `actual_error_rate >= Decimal("0.01")`.
   - Steady-state healthy windows with normal jitter must produce `0` false-positive alerts.

6. **`environment/app/neighbor_profiler.py`**:
   - Implement `attribute_noisy_neighbors(events, *, window_seconds=300, min_shard_requests=20, share_threshold=Decimal("0.45"), queue_inflation_ms=Decimal("50.0")) -> dict[str, Any]` with zero wall-clock calls.
   - Group root/request events by `(shard_id, window_index)`. Establish each shard's healthy baseline queue p95 (median across that shard's lower-half windows, floored at `Decimal("5.0")`).
   - Flag a contention episode in a shard window when:
     - Total shard requests in the window `>= min_shard_requests`,
     - The top-volume tenant accounts for `>= share_threshold` of the shard window's requests, and
     - Co-located victim tenants on that shard experience p95 `queue_wait_ms` exceeding `baseline_queue_p95_ms + queue_inflation_ms`.
   - Aggregate episodes per `(shard_id, culprit_tenant_id)` returning exact `Decimal` strings for `contention_share` (4dp), `peak_victim_queue_p95_ms` (2dp), `baseline_queue_p95_ms` (2dp), `latency_inflation_ms` (2dp), sorted `victim_tenants`, and sorted `episode_windows`.
   - Quiet shards without contention spikes must yield `0` attributions.

### Pillar 4: Tenant-Scoped Trace Triage CLI, V1 Parity & Low Overhead

7. **`environment/tools/trace_triage.py` and `environment/tools/slo_cli.py`**:
   - Implement `summarize_trace(spans, trace_id, expected_tenant_id=None)` checking all 4 required stages (`gateway_ingress`, `tenant_auth`, `db_workload`, `response_emit`), valid parent-child linkage (`orphan_span_ids`, `missing_stages`, `linkage_valid`), cross-tenant leak detection (`cross_tenant_leak`), `slowest_stage`, `slowest_stage_ms`, `total_duration_ms`, `failing_stages`, and `error_codes`.
   - Implement `triage_file(spans_path, *, tenant_id=None, trace_id=None, failing_only=False, top=None)` returning `{"trace_count", "cross_tenant_leak_count", "traces"}` sorted by `total_duration_ms` descending.
   - Provide CLIs:
     - `python3 -m tools.trace_triage --spans <jsonl> [--tenant <id>] [--trace-id <id>] [--failing-only] [--top N] --json`
     - `python3 -m tools.slo_cli evaluate --spans <jsonl> --json`
     - `python3 -m tools.slo_cli neighbors --spans <jsonl> --json`
     - `python3 -m tools.slo_cli triage --spans <jsonl> [--tenant <id>] [--failing-only] [--top N] --json`

8. **V1 API Parity & Overhead Budget**:
   - Every business response field of `POST /v1/requests/execute` (`request_id`, `tenant_id`, `shard_id`, `tier`, `route`, `status_code`, `quota_remaining`, `result_checksum`) must match the uninstrumented V1 engine 100%.
   - Instrumentation p95 overhead (tracing + tenant isolation + redaction + JSONL span flush + Prometheus observation) must remain strictly under `5.0%` of the uninstrumented PostgreSQL baseline p95 latency.
   - Code must pass `ruff check --config pyproject.toml environment` with zero warnings and zero hardcoded dataset IDs/emails/IPs.
