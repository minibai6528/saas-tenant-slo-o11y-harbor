#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""AC2 negative controls verifying 3 named multi-tenant observability regressions are rejected."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class NegativeControl:
    name: str
    description: str
    rel_path: str
    old_snippet: str
    new_snippet: str
    pytest_expr: str


CONTROLS: tuple[NegativeControl, ...] = (
    NegativeControl(
        name="control_1_cross_tenant_trace_leak",
        description="Disable cross-tenant ownership check so tenant B reuses tenant A trace_id",
        rel_path="app/trace_middleware.py",
        old_snippet="if owner is not None and owner != tenant_id:",
        new_snippet="if False and owner is not None and owner != tenant_id:",
        pytest_expr="test_m2_tenant_isolated_trace_propagation",
    ),
    NegativeControl(
        name="control_2_unbounded_user_id_metric_cardinality",
        description="Register banned high-cardinality user_id label on Prometheus request counter",
        rel_path="app/metrics_guard.py",
        old_snippet='req_labels = ("tier", "route", "status_class")',
        new_snippet='req_labels = ("tier", "route", "status_class", "user_id")',
        pytest_expr="test_m3_prometheus_metrics_bounded_cardinality",
    ),
    NegativeControl(
        name="control_3_unredacted_email_in_structured_log",
        description="Bypass email regex redaction so raw tenant email leaks into structured spans",
        rel_path="app/log_scrubber.py",
        old_snippet="cleaned = _EMAIL_RE.sub(lambda m: hash_token(m.group(0)), cleaned)",
        new_snippet="cleaned = cleaned",
        pytest_expr="test_m2_deterministic_pii_and_token_redaction",
    ),
)


def _apply_reference(src_env: Path, patch_path: Path, dst_root: Path) -> Path:
    env_dst = dst_root / "environment"
    shutil.copytree(src_env, env_dst)
    proc = subprocess.run(
        ["patch", "-p1", "--forward", "--batch"],
        input=patch_path.read_text(encoding="utf-8"),
        cwd=str(dst_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed applying reference.patch:\n{proc.stdout}\n{proc.stderr}")
    return env_dst


def main() -> int:
    src_env = Path(os.environ.get("HARBOR_ENV_DIR", "/workspace/environment")).resolve()
    patch_path = Path("/solution/reference.patch")
    tests_dir = Path("/tests")
    all_caught = True

    with tempfile.TemporaryDirectory(prefix="ch17308_neg_") as td:
        td_path = Path(td)
        oracle_root = td_path / "oracle"
        oracle_root.mkdir()
        oracle_env = _apply_reference(src_env, patch_path, oracle_root)

        print("Negative Control Verification Report (saas_tenant_slo_o11y_harbor)")
        print("=" * 70)
        for ctrl in CONTROLS:
            run_env = td_path / ctrl.name
            shutil.copytree(oracle_env, run_env)
            target = run_env / ctrl.rel_path
            text = target.read_text(encoding="utf-8")
            if ctrl.old_snippet not in text:
                print(f"[ERROR] {ctrl.name}: target snippet missing in {ctrl.rel_path}")
                return 1
            target.write_text(
                text.replace(ctrl.old_snippet, ctrl.new_snippet, 1), encoding="utf-8"
            )

            env = os.environ.copy()
            env["HARBOR_ENV_DIR"] = str(run_env)
            env["PYTHONPATH"] = str(run_env)
            env["SAAS_REUSE_SEEDED_DB"] = "1"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-x",
                    "--tb=line",
                    "-o",
                    "cache_dir=/tmp/pytest_cache",
                    str(tests_dir / "test_outputs.py"),
                    "-k",
                    ctrl.pytest_expr,
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            caught = proc.returncode != 0
            if not caught:
                all_caught = False
            combined = (proc.stdout + "\n" + proc.stderr).strip()
            evidence = next(
                (
                    ln
                    for ln in combined.splitlines()
                    if ln.startswith("FAILED ")
                    or "AssertionError" in ln
                    or "ValueError" in ln
                    or "E " in ln
                ),
                combined.splitlines()[-1] if combined.splitlines() else "",
            )
            status = "REJECTED (PASS)" if caught else "ESCAPED (FAIL)"
            print(f"- {ctrl.name}: {status} | exit={proc.returncode}")
            print(f"  desc: {ctrl.description}")
            print(f"  evidence: {evidence[:200]}")

    print("=" * 70)
    verdict = "3/3 negative controls rejected (PASS)" if all_caught else "CONTROL ESCAPED"
    print(f"SUMMARY: {verdict}")
    return 0 if all_caught else 1


if __name__ == "__main__":
    raise SystemExit(main())
