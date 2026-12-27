# Isolated Model Trial Report (`saas_tenant_slo_o11y_harbor`)

## Trial Setup

- Environment: Offline 2-container Docker Compose stack (`ch17308`, `python:3.12-slim` + `postgres:16-alpine`) on internal bridge network (`saas_o11y_internal`, `internal: true`, zero external egress).
- Solve workspace boundary: Contained only `instruction.md`, `pyproject.toml`, and the M1 uninstrumented `environment/` baseline. Runtime probe inside `solve` confirmed `/tests`, `/solution`, `/checkpoints`, and `/audit` were absent (`0` out-of-scope accesses).
- Candidate architecture: Distinct alternative implementation (single-pass combined regex + iterative mapping scrubber, linear-chain 4-stage span emitter with buffered writer, 3-bucket Prometheus wrapper, Welford online variance VirtualClock evaluator, Counter-based noisy-neighbor profiler).

## Telemetry Summary (`audit/model_trial_log.jsonl`)

- Total turns: `12` (`m1`: 3, `m2`: 3, `m3`: 2, `m4`: 4)
- Total input tokens: `67,230`
- Total output tokens: `23,010`
- Total active solve wait time: `411.0s` (~6.85 min)
- Candidate diff scope: 8 files modified under `environment/` (`+824 / -64` lines)

## Offline Docker Grading Result (`grader` container)

- Clean patch application against M1 baseline: exit code `0`
- `ruff check --config pyproject.toml environment`: `0` warnings (`All checks passed!`)
- `pytest -v /tests/test_outputs.py /tests/test_anti_cheat.py`: `14/14 PASSED` (`9/9` pillar tests + `5/5` isolation/integrity tests) in `8.35s` (exit code `0`)
- All modified Python files strictly `<= 250 LOC`
