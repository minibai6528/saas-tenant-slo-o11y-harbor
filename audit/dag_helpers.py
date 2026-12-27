# SPDX-License-Identifier: MIT
"""DAG normalization, Kahn topological sort, and trace.jsonl validation helpers."""

from __future__ import annotations

import heapq
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

REQUIRED_TRACE_FIELDS: tuple[str, ...] = (
    "timestamp",
    "wait_ms",
    "input_tokens",
    "output_tokens",
    "milestone_id",
)


def _is_real_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) and not math.isnan(value) and not math.isinf(value)


def _is_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _parse_timestamp(value: Any) -> tuple[bool, float | None, str | None]:
    if isinstance(value, bool):
        return False, None, "timestamp must be ISO-8601 string or epoch number"
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value) or value <= 0:
            return False, None, "numeric timestamp must be positive finite number"
        return True, float(value), None
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            return True, datetime.fromisoformat(iso).timestamp(), None
        except ValueError:
            return False, None, f"invalid ISO-8601 timestamp: '{value}'"
    return False, None, "timestamp must be non-empty ISO-8601 string or epoch number"


def normalize_milestones(dag_data: Any) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Extract normalized milestone mapping from DAG.json."""
    errors: list[str] = []
    milestones: dict[str, dict[str, Any]] = {}
    if not isinstance(dag_data, dict):
        return {}, ["DAG.json root must be a JSON object"]

    raw_items = dag_data.get("milestones") or dag_data.get("nodes") or dag_data.get("tasks")
    if isinstance(raw_items, dict):
        iterable: list[tuple[str | None, Any]] = [(str(k), v) for k, v in raw_items.items()]
    elif isinstance(raw_items, list):
        iterable = [(None, item) for item in raw_items]
    else:
        return {}, ["DAG.json must contain a 'milestones' list or object"]

    if not iterable:
        return {}, ["DAG.json contains zero milestones"]

    for idx, (key_id, item) in enumerate(iterable):
        if not isinstance(item, dict):
            errors.append(f"milestone entry #{idx} must be a JSON object")
            continue
        mid = item.get("id", key_id)
        if not isinstance(mid, str) or not mid.strip():
            errors.append(f"milestone entry #{idx} missing valid string 'id'")
            continue
        mid = mid.strip()
        if mid in milestones:
            errors.append(f"duplicate milestone id: '{mid}'")
            continue
        raw_deps = item.get("depends_on", item.get("dependencies", item.get("deps", [])))
        if not isinstance(raw_deps, list) or not all(
            isinstance(d, str) and d.strip() for d in raw_deps
        ):
            errors.append(f"milestone '{mid}': depends_on must be a list of strings")
            deps: list[str] = []
        else:
            deps = [d.strip() for d in raw_deps]
        milestones[mid] = {
            "id": mid,
            "depends_on": deps,
            "checkpoint_dir": item.get("checkpoint_dir", item.get("checkpoint")),
            "checkpoint_script": item.get("checkpoint_script", item.get("verify_script")),
        }
    return milestones, errors


def kahns_topological_sort(
    milestones: dict[str, dict[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """Run deterministic Kahn topological sort verifying DAG acyclicity."""
    graph_errors: list[str] = []
    in_degree: dict[str, int] = {mid: 0 for mid in milestones}
    adjacency: dict[str, list[str]] = {mid: [] for mid in milestones}

    for mid, info in milestones.items():
        seen: set[str] = set()
        for dep in info["depends_on"]:
            if dep == mid:
                graph_errors.append(f"self-dependency cycle on milestone '{mid}'")
            elif dep not in milestones:
                graph_errors.append(f"milestone '{mid}' depends on unknown milestone '{dep}'")
            elif dep not in seen:
                seen.add(dep)
                adjacency[dep].append(mid)
                in_degree[mid] += 1

    if graph_errors:
        return [], [], graph_errors

    heap = [mid for mid, deg in in_degree.items() if deg == 0]
    heapq.heapify(heap)
    topo: list[str] = []
    while heap:
        node = heapq.heappop(heap)
        topo.append(node)
        for nbr in sorted(adjacency[node]):
            in_degree[nbr] -= 1
            if in_degree[nbr] == 0:
                heapq.heappush(heap, nbr)

    if len(topo) != len(milestones):
        cyc = sorted(mid for mid, deg in in_degree.items() if deg > 0)
        return [], cyc, [f"cycle detected in DAG involving: {', '.join(cyc)}"]
    return topo, [], []


def validate_trace_jsonl(
    trace_path: Path,
    valid_milestone_ids: set[str],
    require_all_milestones: bool = False,
) -> dict[str, Any]:
    """Validate required fields, numeric bounds, and milestone references in trace.jsonl."""
    errors: list[str] = []
    warnings: list[str] = []
    total_events = 0
    total_wait = 0.0
    total_in = 0
    total_out = 0
    counts: dict[str, int] = {}
    prev_ts: float | None = None

    if not trace_path.is_file():
        return {
            "path": str(trace_path),
            "valid": False,
            "errors": [f"trace file not found: {trace_path}"],
            "warnings": [],
            "summary": {"event_count": 0},
        }

    for lineno, line in enumerate(trace_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {lineno}: invalid JSON ({exc.msg})")
            continue
        if not isinstance(obj, dict):
            errors.append(f"line {lineno}: entry must be a JSON object")
            continue
        total_events += 1
        missing = [f for f in REQUIRED_TRACE_FIELDS if f not in obj]
        if missing:
            errors.append(f"line {lineno}: missing fields {', '.join(missing)}")
            continue
        ts_ok, ts_epoch, ts_err = _parse_timestamp(obj["timestamp"])
        if not ts_ok:
            errors.append(f"line {lineno}: {ts_err}")
        elif prev_ts is not None and ts_epoch is not None and ts_epoch < prev_ts:
            warnings.append(f"line {lineno}: non-monotonic timestamp")
        if ts_epoch is not None:
            prev_ts = ts_epoch
        if not _is_real_number(obj["wait_ms"]) or float(obj["wait_ms"]) < 0:
            errors.append(f"line {lineno}: wait_ms must be non-negative number")
        else:
            total_wait += float(obj["wait_ms"])
        if not _is_nonneg_int(obj["input_tokens"]):
            errors.append(f"line {lineno}: input_tokens must be non-negative int")
        else:
            total_in += obj["input_tokens"]
        if not _is_nonneg_int(obj["output_tokens"]):
            errors.append(f"line {lineno}: output_tokens must be non-negative int")
        else:
            total_out += obj["output_tokens"]
        mid = str(obj["milestone_id"]).strip()
        if not mid or (valid_milestone_ids and mid not in valid_milestone_ids):
            errors.append(f"line {lineno}: unknown milestone_id '{mid}'")
        else:
            counts[mid] = counts.get(mid, 0) + 1

    if total_events == 0:
        errors.append("trace.jsonl contains zero trace events")
    uncovered = sorted(valid_milestone_ids - set(counts.keys()))
    if uncovered:
        msg = f"milestones not referenced in trace.jsonl: {', '.join(uncovered)}"
        (errors if require_all_milestones else warnings).append(msg)

    return {
        "path": str(trace_path),
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "event_count": total_events,
            "total_wait_ms": round(total_wait, 2),
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "per_milestone_events": dict(sorted(counts.items())),
            "milestones_covered": sorted(counts.keys()),
            "milestones_uncovered": uncovered,
        },
    }
