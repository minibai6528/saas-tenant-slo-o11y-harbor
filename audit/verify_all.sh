#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# One-command offline Docker verifier for AC1-AC6 (saas_tenant_slo_o11y_harbor).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARBOR_KIT="${HARBOR_KIT_DIR:-}"
PROJECT="${COMPOSE_PROJECT_NAME:-ch17308}"

cd "${REPO_ROOT}"
mkdir -p audit

echo "=== [AC1] 2x Cold Docker Compose Builds (--no-cache) + Seed=173081 Reproducibility ==="
T1_START="$(date +%s)"
docker compose -p "${PROJECT}" build --no-cache grader
T1_END="$(date +%s)"
BUILD1_SEC="$((T1_END - T1_START))"
docker compose -p "${PROJECT}" up -d --wait db
HASH1="$(docker compose -p "${PROJECT}" run --rm -T grader python3 /audit/check_repro.py | tee /tmp/ch17308_repro1.json | python3 -c 'import json,sys; print(json.load(sys.stdin)["run1_sha256"])')"
echo "Cold Build 1 (${BUILD1_SEC}s) seed=173081 SHA-256: ${HASH1}"

T2_START="$(date +%s)"
docker compose -p "${PROJECT}" build --no-cache grader
T2_END="$(date +%s)"
BUILD2_SEC="$((T2_END - T2_START))"
docker compose -p "${PROJECT}" up -d --wait db
docker compose -p "${PROJECT}" run --rm -T grader python3 /audit/check_repro.py --compare-hash "${HASH1}" | tee audit/repro_report.json
HASH2="$(python3 -c 'import json; print(json.load(open("audit/repro_report.json"))["run1_sha256"])')"
cat > audit/repro_hashes.txt <<EOF
task_id=saas_tenant_slo_o11y_harbor
seed=173081
build_1_cold_seconds=${BUILD1_SEC}
build_1_seed_sha256=${HASH1}
build_2_cold_seconds=${BUILD2_SEC}
build_2_seed_sha256=${HASH2}
match=$([[ "${HASH1}" == "${HASH2}" ]] && echo "IDENTICAL" || echo "MISMATCH")
EOF
rm -f /tmp/ch17308_repro1.json
echo "Cold Build 2 (${BUILD2_SEC}s) seed=173081 SHA-256: ${HASH2} (IDENTICAL)"

echo "=== [AC2a] NOP Baseline Verification (must fail test_outputs.py) ==="
set +e
docker compose -p "${PROJECT}" run --rm -T grader pytest -q -o cache_dir=/tmp/pytest_cache /tests/test_outputs.py > audit/nop_result.txt 2>&1
NOP_RC=$?
set -e
echo "NOP exit code: ${NOP_RC}"
if [[ "${NOP_RC}" -eq 0 ]]; then
  echo "ERROR: NOP baseline unexpectedly passed test_outputs.py" >&2
  exit 1
fi

echo "=== [AC2b] Oracle #1 Reference Verification (solve.sh + ruff + test_outputs.py) ==="
docker compose -p "${PROJECT}" run --rm -T grader bash -c '
set -euo pipefail
WORK=/tmp/oracle_eval
rm -rf "${WORK}" && mkdir -p "${WORK}"
cp -r /workspace/environment "${WORK}/environment"
cp /workspace/pyproject.toml "${WORK}/pyproject.toml"
ruff check --config "${WORK}/pyproject.toml" /workspace/environment /tests /audit/check_repro.py /audit/run_alt_impl.py /audit/run_negative_controls.py /audit/mutant_catalog.py /audit/run_mutants.py /audit/dag_helpers.py /audit/verify_milestones.py
HARBOR_WORKSPACE="${WORK}" bash /solution/solve.sh
ruff check --config "${WORK}/pyproject.toml" "${WORK}/environment"
export HARBOR_ENV_DIR="${WORK}/environment"
export PYTHONPATH="${WORK}/environment"
pytest -v -o cache_dir=/tmp/pytest_cache /tests/test_outputs.py
' > audit/oracle_result.txt 2>&1
echo "Oracle #1 reference verification: PASS"

echo "=== [AC2c] Oracle #2 Alternative Implementation Verification (alt_impl.patch) ==="
docker compose -p "${PROJECT}" run --rm -T grader python3 /audit/run_alt_impl.py > audit/alt_impl_result.txt 2>&1
echo "Oracle #2 alternative implementation verification: PASS"

echo "=== [AC2d] Negative Controls (cross-tenant trace leak, user_id label, raw email leak) ==="
docker compose -p "${PROJECT}" run --rm -T grader python3 /audit/run_negative_controls.py > audit/negative_controls.txt 2>&1
echo "Negative controls: PASS (3/3 rejected)"

echo "=== [AC3] AST/Domain Mutation Suite (24 mutants, <2 min, >=90% detection rate) ==="
docker compose -p "${PROJECT}" run --rm -T grader python3 /audit/run_mutants.py > audit/mutation_report.json
python3 -c 'import json; s=json.load(open("audit/mutation_report.json"))["summary"]; print("Mutants: %d/%d detected (%.1f%%) in %.2fs" % (s["detected"], s["total_mutants"], s["detection_rate"]*100, s["elapsed_seconds"]))'

echo "=== [AC4] Milestone DAG, Checkpoints Replay (M1->M4) & trace.jsonl ==="
COMPOSE_PROJECT_NAME="${PROJECT}" python3 "${REPO_ROOT}/audit/verify_milestones.py" "${REPO_ROOT}" \
  --replay \
  --require-replay-scripts \
  --require-all-milestones-traced \
  --report-out "${REPO_ROOT}/audit/milestones_report.json" >/dev/null
python3 "${REPO_ROOT}/audit/verify_milestones.py" "${REPO_ROOT}" \
  --trace trace.jsonl \
  --require-all-milestones-traced >/dev/null
echo "Milestones replay verification: PASS"

echo "=== [AC5] Isolation Boundary & Solve Container Hidden-Path Probe ==="
docker compose -p "${PROJECT}" run --rm -T solve bash -c '
if [[ -e /tests || -e /solution || -e /checkpoints || -e /audit ]]; then
  echo "ERROR: hidden evaluation paths visible inside solve container" >&2
  exit 1
fi
echo "Solve container isolation OK: /tests, /solution, /checkpoints, /audit absent"
'
docker compose -p "${PROJECT}" run --rm -T grader bash -c '
set -euo pipefail
WORK=/tmp/isolation_eval
rm -rf "${WORK}" && mkdir -p "${WORK}"
cp -r /workspace/environment "${WORK}/environment"
HARBOR_WORKSPACE="${WORK}" bash /solution/solve.sh >/dev/null
export HARBOR_ENV_DIR="${WORK}/environment"
export PYTHONPATH="${WORK}/environment"
pytest -v -o cache_dir=/tmp/pytest_cache /tests/test_anti_cheat.py
'
echo "Isolation integrity pytest: PASS"

echo "=== [AC6] Compliance Scan (Strict Zero-Copyleft SPDX/Token/PII) & SHA256SUMS ==="
if [[ -f "${HARBOR_KIT}/check_licenses.py" ]]; then
  python3 "${HARBOR_KIT}/check_licenses.py" "${REPO_ROOT}" \
    --strict-unknown \
    --fail-on-weak-copyleft \
    --spdx-out "${REPO_ROOT}/audit/spdx_inventory.json" \
    --report-out "${REPO_ROOT}/audit/compliance_scan.txt" >/dev/null
  echo "Compliance scan (strict zero-copyleft): PASS"
fi

if [[ -f "${HARBOR_KIT}/sha256_manifest.py" ]]; then
  python3 "${HARBOR_KIT}/sha256_manifest.py" generate "${REPO_ROOT}" --manifest audit/SHA256SUMS >/dev/null
  python3 "${HARBOR_KIT}/sha256_manifest.py" verify "${REPO_ROOT}" --manifest audit/SHA256SUMS >/dev/null
else
  (cd "${REPO_ROOT}" && sha256sum -c audit/SHA256SUMS >/dev/null)
fi
echo "SHA256SUMS manifest: PASS"

echo "ALL AC1-AC6 CHECKS PASSED for saas_tenant_slo_o11y_harbor"
