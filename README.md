# saas_tenant_slo_o11y_harbor

Offline Harbor Ultra Long Horizon benchmark (`B4`: SaaS Multi-Tenant Observability Engineering, `hard`, `seed=173081`).

## Overview

This benchmark packages an offline 2-container multi-tenant SaaS API and PostgreSQL 16 control plane (`python:3.12-slim` with baked wheelhouse + `postgres:16-alpine`, `<= 2 vCPU`, `<= 1.5 GB RAM`, internal Docker bridge with zero external egress).

Starting from an uninstrumented V1 multi-tenant API (`environment/`), the task retrofits four coupled observability pillars while keeping 100% V1 tenant API response parity and `< 5.0%` p95 latency overhead:

1. Tenant-isolated W3C `traceparent` 4-stage JSONL span propagation (`gateway_ingress`, `tenant_auth`, `db_workload`, `response_emit`) with deterministic SHA-256 redaction of emails, IPv4/IPv6 addresses, bearer tokens, and tenant API keys.
2. Bounded-cardinality Prometheus `/metrics` exposition (`< 350` active time series across 35 tenants and 3,800 synthetic requests, zero high-cardinality labels) paired with exact `Decimal` (`ROUND_HALF_EVEN`) per-tenant SLO error budgets.
3. VirtualClock multi-window burn-rate and `> 3-sigma` silent-drift SLO alerts (zero wall-clock calls, zero false positives on steady state) plus shared-shard noisy-neighbor latency attribution.
4. Tenant-scoped trace triage and SLO evaluation CLIs (`tools/trace_triage.py`, `tools/slo_cli.py`) preserving 100% V1 API parity and `< 5.0%` p95 instrumentation overhead.

## Quick Verification

Docker-free structural, patch, and manifest self-check:

```bash
bash audit/lightweight_check.sh
```

Full offline Docker AC1-AC6 verification (2x `--no-cache` cold builds, `seed=173081` SHA-256 reproducibility, NOP vs Oracle #1 vs Oracle #2, 3 negative controls, 24 AST/domain mutants, M1-M4 live checkpoint replay, isolation checks, strict zero-copyleft compliance scan, and `SHA256SUMS`):

```bash
bash audit/verify_all.sh
```

## Layout

- `task.yaml`, `task.toml`, `instruction.md`: Harbor task metadata and specification
- `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `requirements.lock`, `pyproject.toml`: offline build and static lint definitions
- `environment/`: M1 uninstrumented multi-tenant SaaS baseline, SQL schema/migrations, `seed=173081` generator, and CLI stubs
- `solution/`: `solve.sh`, `reference.patch` (Oracle #1), and `alt_impl.patch` (Oracle #2)
- `tests/`: behavior-only verification suite (`test_outputs.py` + pillar modules) and `test_anti_cheat.py`
- `milestones/`, `checkpoints/m1..m4/`, `trace.jsonl`: acyclic DAG, live-replayed milestone checkpoints, and trace telemetry
- `audit/`: offline verification harness, 24-mutant suite, negative controls, isolated model trial records, SPDX inventory, compliance scan, and `SHA256SUMS`
