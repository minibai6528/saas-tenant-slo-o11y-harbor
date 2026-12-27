# SPDX-License-Identifier: MIT
"""Pillar 4 tests: trace triage CLI, slo_cli, 100% V1 parity, and <5% p95 overhead (M4)."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app.clock import VirtualClock
from app.metrics_guard import MetricsGuard
from app.tenant_api import TenantServicePipeline, create_app
from app.trace_middleware import TraceMiddleware
from app.workload_engine import WorkloadEngine
from helpers import asgi_request, find_raw_sensitive_leaks, load_seeded_requests
from slo_fixtures import ReplayDB, build_noisy_neighbor_stream
from tools.trace_triage import summarize_trace, triage_file


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def test_m4_trace_triage_and_slo_cli_end_to_end(seeded_db: Any, tmp_path: Path) -> None:
    """M4: trace_triage & slo_cli accurately report slow/failing/isolated traces with 0 leaks."""
    db, _ = seeded_db
    trace_file = tmp_path / "m4_triage.jsonl"
    app = create_app(db=db, clock=VirtualClock(), trace_path=trace_file)
    reqs = load_seeded_requests(db, limit=6)

    req_ok = reqs[0].model_copy(update={"request_id": "req_tr_ok", "tenant_id": "tenant_001"})
    req_slow = reqs[1].model_copy(update={"request_id": "req_tr_slow", "tenant_id": "tenant_001"})
    req_fail = reqs[2].model_copy(
        update={
            "request_id": "req_tr_fail",
            "tenant_id": "tenant_002",
            "actor_email": "incident.ops@tenant002.example.test",
            "client_ip": "198.51.100.144",
            "error_detail": (
                "db fail for incident.ops@tenant002.example.test saas_key_1234567890abcdef"
            ),
        }
    )

    _, _, b_ok = asgi_request(
        app, "POST", "/v1/requests/execute", json_body=req_ok.model_dump(mode="json")
    )
    _, _, b_slow = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_slow.model_dump(mode="json"),
        headers={"X-Tenant-Fault-Mode": "db_slow_ms:180"},
    )
    _, _, b_fail = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_fail.model_dump(mode="json"),
        headers={"X-Tenant-Fault-Mode": "db_error"},
    )
    app.state.tracer.close()

    tid_ok = json.loads(b_ok)["trace_id"]
    tid_slow = json.loads(b_slow)["trace_id"]
    tid_fail = json.loads(b_fail)["trace_id"]

    res_slow = triage_file(trace_file, trace_id=tid_slow)
    tr_slow = res_slow["traces"][0]
    assert tr_slow["linkage_valid"] is True
    assert tr_slow["cross_tenant_leak"] is False
    assert tr_slow["slowest_stage"] == "db_workload"
    assert tr_slow["slowest_stage_ms"] >= 180.0

    res_fail = triage_file(trace_file, trace_id=tid_fail)
    tr_fail = res_fail["traces"][0]
    assert tr_fail["linkage_valid"] is True
    assert "db_workload" in tr_fail["failing_stages"]
    assert "db_error" in tr_fail["error_codes"]
    assert find_raw_sensitive_leaks(json.dumps(tr_fail)) == []

    # Verify CLI subcommands for trace_triage and slo_cli.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(os.environ.get("HARBOR_ENV_DIR", "/workspace/environment")))
    neighbor_file = tmp_path / "neighbors.jsonl"
    neighbor_lines = [json.dumps(e) for e in build_noisy_neighbor_stream()]
    neighbor_file.write_text("\n".join(neighbor_lines) + "\n", encoding="utf-8")

    py = sys.executable
    cli_checks = (
        [py, "-m", "tools.trace_triage", "--spans", str(trace_file), "--top", "2", "--json"],
        [
            py, "-m", "tools.slo_cli", "triage", "--spans", str(trace_file),
            "--tenant", "tenant_002", "--failing-only", "--json",
        ],
        [py, "-m", "tools.slo_cli", "evaluate", "--spans", str(trace_file), "--json"],
        [py, "-m", "tools.slo_cli", "neighbors", "--spans", str(neighbor_file), "--json"],
    )
    for cmd in cli_checks:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
        assert proc.returncode == 0, proc.stderr
        assert find_raw_sensitive_leaks(proc.stdout) == []
        parsed = json.loads(proc.stdout)
        if "neighbors" in cmd:
            assert parsed["attribution_count"] == 1
            assert parsed["attributions"][0]["culprit_tenant_id"] == "tenant_013"
        elif "--failing-only" in cmd:
            assert parsed["cross_tenant_leak_count"] == 0
            assert [t["trace_id"] for t in parsed["traces"]] == [tid_fail]
        elif "trace_triage" in cmd[2]:
            assert parsed["traces"][0]["trace_id"] == tid_slow
            assert all(t["trace_id"] != tid_ok for t in parsed["traces"][:1])

    broken = [
        {
            "trace_id": "a" * 32, "span_id": "1" * 16, "parent_span_id": None,
            "tenant_id": "tenant_001", "stage": "gateway_ingress",
            "status": "ok", "duration_ms": 5.0, "attributes": {},
        },
        {
            "trace_id": "a" * 32, "span_id": "2" * 16, "parent_span_id": "f" * 16,
            "tenant_id": "tenant_002", "stage": "db_workload",
            "status": "ok", "duration_ms": 2.0, "attributes": {},
        },
    ]
    bad_sum = summarize_trace(broken, "a" * 32, expected_tenant_id="tenant_001")
    assert bad_sum["linkage_valid"] is False
    assert bad_sum["cross_tenant_leak"] is True
    assert "2" * 16 in bad_sum["orphan_span_ids"]
    assert "tenant_auth" in bad_sum["missing_stages"]


def _parity_tuple(out: Any) -> tuple[Any, ...]:
    return (
        out.request_id,
        out.tenant_id,
        out.shard_id,
        out.tier,
        out.route,
        out.status_code,
        out.quota_remaining,
        out.result_checksum,
    )


def test_m4_tenant_api_v1_parity_and_overhead_under_5_pct(
    seeded_db: Any, tmp_path: Path
) -> None:
    """M4: 100% V1 tenant API business parity and <5.0% p95 observability overhead."""
    db, _ = seeded_db
    reqs = load_seeded_requests(db, limit=240)

    with db.cursor(commit=True) as cur:
        cur.execute("TRUNCATE TABLE quota_usage")
        cur.execute(
            "SELECT tenant_id, tier, shard_id, slo_availability_bps, slo_p95_ms, quota_rpm, active "
            "FROM tenants"
        )
        tenant_cache = {str(r[0]): tuple(r) for r in cur.fetchall()}

    base_engine = WorkloadEngine(db, VirtualClock())
    base_outputs: list[tuple[Any, ...]] = []
    pg_base_durs: list[float] = []
    for req in reqs:
        t0 = time.perf_counter()
        out = base_engine.execute(req).response
        pg_base_durs.append((time.perf_counter() - t0) * 1000.0)
        base_outputs.append(_parity_tuple(out))

    with db.cursor(commit=True) as cur:
        cur.execute("TRUNCATE TABLE quota_usage")
    trace_file = tmp_path / "m4_parity.jsonl"
    tracer = TraceMiddleware(trace_path=trace_file)
    metrics = MetricsGuard()
    assert tracer.enabled is True and metrics.enabled is True
    obs_pipe = TenantServicePipeline(db=db, clock=VirtualClock(), tracer=tracer, metrics=metrics)

    mismatches = 0
    for idx, req in enumerate(reqs):
        got, tp = obs_pipe.execute_request(req)
        assert got.trace_id is not None and tp is not None
        if _parity_tuple(got) != base_outputs[idx]:
            mismatches += 1
    tracer.close()
    assert mismatches == 0, f"V1 tenant API parity violations: {mismatches}"

    pg_base_p95_ms = _p95(pg_base_durs)
    replay_db = ReplayDB(tenant_cache)
    r_engine = WorkloadEngine(replay_db, VirtualClock())
    bench_trace = tmp_path / "m4_bench.jsonl"
    bench_tracer = TraceMiddleware(trace_path=bench_trace)
    bench_pipe = TenantServicePipeline(
        db=replay_db, clock=VirtualClock(), tracer=bench_tracer, metrics=MetricsGuard()
    )

    bench_reqs = reqs[:160]
    for r in bench_reqs[:20]:
        r_engine.execute(r)
        bench_pipe.execute_request(r)
    replay_db.reset_usage()

    round_deltas: list[float] = []
    for _ in range(3):
        u_durs: list[float] = []
        i_durs: list[float] = []
        for idx, r in enumerate(bench_reqs):
            if idx % 2 == 0:
                t0 = time.perf_counter()
                r_engine.execute(r)
                u_durs.append((time.perf_counter() - t0) * 1000.0)
                t1 = time.perf_counter()
                bench_pipe.execute_request(r)
                i_durs.append((time.perf_counter() - t1) * 1000.0)
            else:
                t1 = time.perf_counter()
                bench_pipe.execute_request(r)
                i_durs.append((time.perf_counter() - t1) * 1000.0)
                t0 = time.perf_counter()
                r_engine.execute(r)
                u_durs.append((time.perf_counter() - t0) * 1000.0)
        round_deltas.append(max(0.0, _p95(i_durs) - _p95(u_durs)))

    bench_tracer.close()
    assert len([ln for ln in bench_trace.read_text(encoding="utf-8").splitlines() if ln]) >= 640

    obs_delta_p95_ms = sorted(round_deltas)[1]
    overhead_pct = (obs_delta_p95_ms / max(pg_base_p95_ms, 1e-6)) * 100.0
    assert overhead_pct < 5.0, (
        f"p95 observability overhead exceeded 5.0%: pg_base_p95={pg_base_p95_ms:.3f}ms "
        f"obs_delta_p95={obs_delta_p95_ms:.3f}ms overhead={overhead_pct:.2f}%"
    )
