#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Checkpoint M1 verifier: validates seed=173081 baseline and M2-M4 unimplemented boundaries.

set -euo pipefail

PROJECT="${COMPOSE_PROJECT_NAME:-ch17308}"
docker compose -p "${PROJECT}" up -d --wait db >/dev/null
docker compose -p "${PROJECT}" run --rm -T grader bash -c '
set -euo pipefail
pytest -q -o cache_dir=/tmp/pytest_cache /tests/test_outputs.py -k "test_m1_"
python3 - <<PY
from app.log_scrubber import hash_token
from app.metrics_guard import MetricsGuard
from app.neighbor_profiler import attribute_noisy_neighbors
from app.slo_budget import evaluate_slo_windows

for label, fn in (
    ("M2 hash_token", lambda: hash_token("probe@tenant001.example.test")),
    ("M3 render_prometheus", lambda: MetricsGuard().render_prometheus()),
    ("M4 evaluate_slo_windows", lambda: evaluate_slo_windows([])),
    ("M4 attribute_noisy_neighbors", lambda: attribute_noisy_neighbors([])),
):
    try:
        fn()
        raise SystemExit(f"M1 baseline unexpectedly implemented {label}")
    except NotImplementedError:
        pass
print("M1 boundary check OK: M2-M4 unimplemented in baseline")
PY
'
