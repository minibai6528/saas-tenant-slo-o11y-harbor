#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Harbor milestone DAG, checkpoint replay, and trace.jsonl validator."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dag_helpers import (  # noqa: E402
    kahns_topological_sort,
    normalize_milestones,
    validate_trace_jsonl,
)

DEFAULT_SCRIPTS: tuple[str, ...] = ("verify.sh", "check.sh", "verify.py")


def _resolve_dir(mid: str, explicit: str | None, dag_dir: Path, repo_root: Path) -> Path:
    if explicit:
        raw = Path(explicit)
        if raw.is_absolute():
            return raw
        for base in (dag_dir, repo_root):
            if (base / raw).exists():
                return base / raw
        return repo_root / raw
    return repo_root / "checkpoints" / mid


def _find_script(cp_dir: Path, explicit: str | None, repo_root: Path) -> Path | None:
    if explicit:
        raw = Path(explicit)
        if raw.is_absolute():
            return raw
        for base in (cp_dir, repo_root):
            if (base / raw).is_file():
                return base / raw
        return cp_dir / raw
    for name in DEFAULT_SCRIPTS:
        if (cp_dir / name).is_file():
            return cp_dir / name
    return None


def _run_script(script_path: Path, cwd: Path, timeout_sec: int) -> dict[str, Any]:
    start = time.monotonic()
    if script_path.suffix == ".py":
        cmd = [sys.executable, str(script_path)]
    elif os.access(script_path, os.X_OK):
        cmd = [str(script_path)]
    else:
        cmd = ["bash", str(script_path)]
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_sec, check=False
        )
        return {
            "script": str(script_path),
            "exit_code": proc.returncode,
            "passed": proc.returncode == 0,
            "duration_ms": round((time.monotonic() - start) * 1000.0, 2),
            "stdout_tail": proc.stdout[-1000:],
            "stderr_tail": proc.stderr[-1000:],
        }
    except subprocess.TimeoutExpired:
        return {
            "script": str(script_path),
            "exit_code": -1,
            "passed": False,
            "duration_ms": round((time.monotonic() - start) * 1000.0, 2),
            "stdout_tail": "",
            "stderr_tail": f"timed out after {timeout_sec}s",
        }


def verify_milestones(
    repo_root: Path,
    *,
    dag_arg: str = "milestones/DAG.json",
    trace_arg: str | None = None,
    replay: bool = False,
    replay_timeout: int = 120,
    require_replay_scripts: bool = False,
    require_all_milestones_traced: bool = False,
) -> dict[str, Any]:
    root = repo_root.resolve()
    dag_path = (root / dag_arg).resolve()
    trace_path = (root / trace_arg).resolve() if trace_arg else (dag_path.parent / "trace.jsonl")

    errors: list[str] = []
    warnings: list[str] = []
    topo: list[str] = []
    cycles: list[str] = []
    checkpoints: dict[str, dict[str, Any]] = {}
    replay_results: dict[str, dict[str, Any]] = {}
    milestones: dict[str, dict[str, Any]] = {}

    if not dag_path.is_file():
        errors.append(f"DAG file not found: {dag_path}")
    else:
        dag_data = json.loads(dag_path.read_text(encoding="utf-8"))
        milestones, norm_err = normalize_milestones(dag_data)
        errors.extend(norm_err)
        if milestones and not norm_err:
            topo, cycles, g_err = kahns_topological_sort(milestones)
            errors.extend(g_err)
        for mid in sorted(milestones):
            info = milestones[mid]
            cp_dir = _resolve_dir(mid, info["checkpoint_dir"], dag_path.parent, root)
            exists = cp_dir.is_dir()
            if not exists:
                errors.append(f"milestone '{mid}': checkpoint dir missing: {cp_dir}")
            script = _find_script(cp_dir, info["checkpoint_script"], root) if exists else None
            checkpoints[mid] = {
                "checkpoint_dir": str(cp_dir),
                "exists": exists,
                "script": str(script) if script and script.is_file() else None,
            }
        if replay and topo:
            for mid in topo:
                script_str = checkpoints.get(mid, {}).get("script")
                if not script_str:
                    msg = f"milestone '{mid}': missing checkpoint script"
                    (errors if require_replay_scripts else warnings).append(msg)
                    continue
                res = _run_script(Path(script_str), root, replay_timeout)
                replay_results[mid] = res
                if not res["passed"]:
                    errors.append(f"milestone '{mid}': script failed (exit={res['exit_code']})")

    trace_res = validate_trace_jsonl(trace_path, set(milestones), require_all_milestones_traced)
    errors.extend(trace_res["errors"])
    warnings.extend(trace_res["warnings"])

    return {
        "status": "PASS" if not errors else "FAIL",
        "repo_root": str(root),
        "dag_path": str(dag_path),
        "milestone_count": len(milestones),
        "acyclic": not cycles and len(topo) == len(milestones) and len(milestones) > 0,
        "topological_order": topo,
        "cycle_nodes": cycles,
        "checkpoints": checkpoints,
        "replay_executed": replay,
        "replay_results": replay_results,
        "trace": trace_res,
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Harbor DAG, checkpoints, and trace.")
    parser.add_argument("target", nargs="?", default=".")
    parser.add_argument("--dag", default="milestones/DAG.json")
    parser.add_argument("--trace", default=None)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--replay-timeout", type=int, default=120)
    parser.add_argument("--require-replay-scripts", action="store_true")
    parser.add_argument("--require-all-milestones-traced", action="store_true")
    parser.add_argument("--report-out", default=None)
    args = parser.parse_args(argv)

    result = verify_milestones(
        Path(args.target),
        dag_arg=args.dag,
        trace_arg=args.trace,
        replay=args.replay,
        replay_timeout=args.replay_timeout,
        require_replay_scripts=args.require_replay_scripts,
        require_all_milestones_traced=args.require_all_milestones_traced,
    )
    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.report_out:
        out_path = Path(args.report_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
