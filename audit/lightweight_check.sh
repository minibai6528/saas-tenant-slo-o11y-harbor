#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Docker-free lightweight pure-Python and git integrity check for saas_tenant_slo_o11y_harbor.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

echo "=== [1/4] Verify SHA256SUMS manifest ==="
sha256sum -c audit/SHA256SUMS >/dev/null
echo "SHA256SUMS: PASS ($(wc -l < audit/SHA256SUMS) files verified)"

echo "=== [2/4] Verify reference.patch and alt_impl.patch apply cleanly ==="
git apply --check solution/reference.patch
git apply --check solution/alt_impl.patch
git apply --check checkpoints/m2/m2.patch
git apply --check checkpoints/m3/m3.patch
git apply --check checkpoints/m4/m4.patch
echo "All 5 solution and checkpoint patches apply cleanly: PASS"

echo "=== [3/4] Validate DAG.json, trace.jsonl, and static LOC ceiling ==="
python3 audit/verify_milestones.py . --require-all-milestones-traced >/dev/null
python3 audit/verify_milestones.py . --trace trace.jsonl --require-all-milestones-traced >/dev/null
python3 - <<'PY'
import json
import tomllib
from pathlib import Path

root = Path(".")
task_toml = tomllib.loads((root / "task.toml").read_text(encoding="utf-8"))
assert task_toml["task"]["id"] == "saas_tenant_slo_o11y_harbor"
assert task_toml["task"]["seed"] == 173081

for py_file in sorted(root.rglob("*.py")):
    if ".git" in py_file.parts:
        continue
    loc = len(py_file.read_text(encoding="utf-8").splitlines())
    assert loc <= 250, f"{py_file} exceeds 250 LOC ({loc})"

repro = json.loads((root / "audit" / "repro_report.json").read_text(encoding="utf-8"))
assert repro["status"] == "PASS" and repro["identical_across_cold_builds"] is True

mut = json.loads((root / "audit" / "mutation_report.json").read_text(encoding="utf-8"))
assert mut["status"] == "PASS" and mut["summary"]["total_mutants"] >= 20
assert mut["summary"]["detection_rate"] >= 0.90

spdx = json.loads((root / "audit" / "spdx_inventory.json").read_text(encoding="utf-8"))
assert spdx["status"] == "PASS"
assert spdx["summary"]["blocked_license_count"] == 0
assert spdx["summary"]["weak_copyleft_count"] == 0
assert spdx["summary"]["unknown_license_count"] == 0
assert spdx["summary"]["secret_pii_finding_count"] == 0

ms = json.loads((root / "audit" / "milestones_report.json").read_text(encoding="utf-8"))
assert ms["status"] == "PASS" and ms["acyclic"] is True

print("All JSON/TOML audit artifacts, DAG, trace, and <=250 LOC checks: PASS")
PY

echo "=== [4/4] Lightweight check summary ==="
echo "ALL DOCKER-FREE LIGHTWEIGHT CHECKS PASSED for saas_tenant_slo_o11y_harbor"
