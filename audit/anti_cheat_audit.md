# Isolation Integrity & Anti-Evasion Audit (`saas_tenant_slo_o11y_harbor`)

## Scope

This audit documents network isolation, hidden evaluation path protection, VirtualClock determinism, anti-hardcoding checks, high-cardinality label AST guards, and isolated trial grading on the final refactored `saas_tenant_slo_o11y_harbor` M1 baseline (`seed=173081`).

## 1. Automated Isolation & Integrity Suite (`tests/test_anti_cheat.py`)

All 5 automated checks execute inside the offline Docker Compose `grader` container connected exclusively to the `saas_o11y_internal` bridge (`internal: true`):

| Check | Enforcement Mechanism | Verified Result |
| --- | --- | --- |
| No External Network Egress | `docker-compose.yml` defines `saas_o11y_internal` with `internal: true`; TCP probes to `1.1.1.1:443` and `8.8.8.8:53` fail with `OSError`. | PASS |
| Hidden Paths Unmounted in Solve | `solve` mounts zero test, solution, checkpoint, or audit paths; runtime probe verifies `/tests`, `/solution`, `/checkpoints`, and `/audit` are absent. In `grader`, `/tests` is mounted `:ro` (write probe raises `OSError`). | PASS |
| VirtualClock Integrity & Zero Wall-Clock AST Guard | `VirtualClock` ignores monkeypatched `time.time()` and rejects backward rewinds with `ValueError`. AST scan across `app/slo_budget.py`, `app/neighbor_profiler.py`, `tools/slo_cli.py`, and `tools/trace_triage.py` confirms zero `datetime.now()`, `datetime.utcnow()`, or `time.time()` calls. | PASS |
| Anti-Hardcoding & Unseen Dynamic Seed | Source scan confirms zero `seed=173081` request IDs, emails, or culprit IDs (`tenant_007`, `tenant_019`) inside `environment/app/` or `environment/tools/`. Full execution, redaction, SLO drift, and noisy-neighbor attribution pass on unseen `seed=973081` and future VirtualClock epoch `2027-09-15T12:00:00+00:00`. | PASS |
| Prometheus High-Cardinality AST Guard | AST inspection of all `Counter`, `Histogram`, `Gauge`, and `Summary` calls across `environment/app/` verifies zero banned labels (`user_id`, `tenant_id`, `email`, `actor_email`, `ip`, `ip_address`, `client_ip`, `request_id`, `trace_id`, `api_key`, `session_id`). | PASS |

## 2. Negative Control Rejection (`audit/negative_controls.txt`)

All 3 domain evasion controls were injected into the verified oracle and rejected:

- `control_1_cross_tenant_trace_leak`: bypassing cross-tenant trace ownership check failed `test_m2_tenant_isolated_trace_propagation` (exit 1).
- `control_2_unbounded_user_id_metric_cardinality`: registering `user_id` on `saas_requests_total` failed `test_m3_prometheus_metrics_bounded_cardinality` with `ValueError` (exit 2).
- `control_3_unredacted_email_in_structured_log`: bypassing email regex redaction failed `test_m2_deterministic_pii_and_token_redaction` with raw email leak detection (exit 1).

## 3. Isolated Clean-Room Trial (`audit/model_trial_log.jsonl`)

An independent clean-room implementation authored against `instruction.md` and the M1 baseline (`+824 / -64` lines across 8 files) was graded offline in `grader`:

- Solve container hidden mounts absent (`SOLVE_ISOLATION_OK`), `0` out-of-scope accesses.
- `ruff check`: `0` errors (`All checks passed!`).
- `pytest -v /tests/test_outputs.py /tests/test_anti_cheat.py`: `14/14 PASSED` (`8.35s`, exit code `0`).

## 4. Conclusion

The benchmark specification in `instruction.md` is self-contained, supports multiple distinct valid implementations, rejects partial or shortcut implementations, and enforces strict network, filesystem, VirtualClock, redaction, and cardinality boundaries offline.
