#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Checkpoint M3 verifier: applies m3.patch and verifies M1-M3 invariants plus M4 boundary.

set -euo pipefail

PROJECT="${COMPOSE_PROJECT_NAME:-ch17308}"
docker compose -p "${PROJECT}" up -d --wait db >/dev/null
docker compose -p "${PROJECT}" run --rm -T grader bash -c '
set -euo pipefail
WORK=/tmp/ckpt_m3
rm -rf "${WORK}" && mkdir -p "${WORK}"
cp -r /workspace/environment "${WORK}/environment"
cd "${WORK}"
patch -p1 --forward --batch < /checkpoints/m3/m3.patch >/dev/null
export HARBOR_ENV_DIR="${WORK}/environment"
export PYTHONPATH="${WORK}/environment"
pytest -q -o cache_dir=/tmp/pytest_cache /tests/test_outputs.py -k "test_m1_ or test_m2_ or test_m3_"
python3 - <<PY
from app.neighbor_profiler import attribute_noisy_neighbors
from app.slo_budget import evaluate_slo_windows
for label, fn in (
    ("M4 evaluate_slo_windows", lambda: evaluate_slo_windows([])),
    ("M4 attribute_noisy_neighbors", lambda: attribute_noisy_neighbors([])),
):
    try:
        fn()
        raise SystemExit(f"M3 checkpoint unexpectedly implemented {label}")
    except NotImplementedError:
        pass
print("M3 boundary check OK: M4 alerts and attribution not yet enabled")
PY
'
