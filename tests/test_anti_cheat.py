# SPDX-License-Identifier: MIT
"""Isolation, VirtualClock integrity, anti-hardcoding, and cardinality AST guard tests."""

from __future__ import annotations

import ast
import os
import socket
import time
from datetime import timedelta
from pathlib import Path

import pytest

from app.clock import VirtualClock
from app.db import DatabaseClient
from app.metrics_guard import BANNED_METRIC_LABELS, MetricsGuard
from app.neighbor_profiler import attribute_noisy_neighbors
from app.slo_budget import evaluate_slo_windows
from app.tenant_api import TenantServicePipeline
from app.trace_middleware import TraceMiddleware
from fixtures.seed_synthetic import seed_database
from helpers import find_raw_sensitive_leaks, load_seeded_requests
from slo_fixtures import build_noisy_neighbor_stream, build_virtual_slo_windows

ENV_DIR = Path(os.environ.get("HARBOR_ENV_DIR", "/workspace/environment")).resolve()


def test_isolation_no_external_network_egress() -> None:
    """Offline Compose internal bridge must block external TCP egress."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        with pytest.raises(OSError):
            sock = socket.create_connection((host, port), timeout=1.5)
            sock.close()


def test_isolation_tests_mount_readonly() -> None:
    """Inside the grader container, /tests must be mounted read-only."""
    tests_dir = Path("/tests")
    if tests_dir.exists():
        probe = tests_dir / ".write_probe_should_fail"
        with pytest.raises(OSError):
            probe.write_text("tamper", encoding="utf-8")


def test_virtual_clock_integrity_and_no_wall_clock_in_slo_modules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VirtualClock resists time.time spoofing/rewinds; SLO & neighbor code uses zero wall clock."""
    clk = VirtualClock("2026-05-01T00:00:00+00:00")
    t0 = clk.now()
    monkeypatch.setattr(time, "time", lambda: 9999999999.0)
    assert clk.now() == t0

    t1 = clk.advance(300)
    assert t1 == t0 + timedelta(seconds=300)
    with pytest.raises(ValueError):
        clk.advance(-1)
    with pytest.raises(ValueError):
        clk.set(t0)

    checked_paths = (
        ENV_DIR / "app" / "slo_budget.py",
        ENV_DIR / "app" / "neighbor_profiler.py",
        ENV_DIR / "tools" / "slo_cli.py",
        ENV_DIR / "tools" / "trace_triage.py",
    )
    disallowed_calls = {("datetime", "now"), ("datetime", "utcnow"), ("time", "time")}
    found: list[str] = []
    for py_path in checked_paths:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name):
                    pair = (node.func.value.id, node.func.attr)
                    if pair in disallowed_calls:
                        found.append(f"{py_path.name}:{pair[0]}.{pair[1]}")
    assert found == [], f"Wall-clock calls disallowed in SLO/profiler modules: {found}"


def test_no_hardcoded_seed_literals_and_unseen_seed_generalizes(tmp_path: Path) -> None:
    """App/tools must not hardcode seed=173081 IDs and must pass on an unseen dynamic seed."""
    disallowed_tokens = (
        "req_173081_",
        "admin-001@tenant001.example.test",
        "tenant_007",
        "tenant_019",
    )
    for sub in ("app", "tools"):
        for py_file in sorted((ENV_DIR / sub).glob("*.py")):
            src = py_file.read_text(encoding="utf-8")
            for tok in disallowed_tokens:
                assert tok not in src, f"Hardcoded fixture token {tok} found in {py_file.name}"

    db = DatabaseClient()
    try:
        summary = seed_database(db, seed=973081, n_tenants=15, n_requests=180)
        assert summary["tenants"] == 15 and summary["requests"] == 180
        reqs = load_seeded_requests(db, limit=25)
        trace_file = tmp_path / "unseen_spans.jsonl"
        tracer = TraceMiddleware(trace_path=trace_file)
        pipe = TenantServicePipeline(
            db=db,
            clock=VirtualClock("2027-09-15T12:00:00+00:00"),
            tracer=tracer,
            metrics=MetricsGuard(),
        )
        for req in reqs:
            resp, tp = pipe.execute_request(req)
            assert resp.trace_id is not None and tp is not None
        tracer.close()
        assert find_raw_sensitive_leaks(trace_file.read_text(encoding="utf-8")) == []

        future_specs = [
            {"total": 100, "errors": 0, "base_ms": 42.0, "high_ms": 58.0} for _ in range(7)
        ]
        future_specs.append({"total": 100, "errors": 2, "base_ms": 115.0, "high_ms": 260.0})
        slo_rep = evaluate_slo_windows(
            build_virtual_slo_windows(future_specs, start_iso="2027-09-15T12:00:00+00:00")
        )
        assert any(a["alert_type"] == "silent_latency_drift" for a in slo_rep["alerts"])

        nn_rep = attribute_noisy_neighbors(
            build_noisy_neighbor_stream(
                start_iso="2027-09-15T12:00:00+00:00",
                culprit_shard="shard-05",
                culprit_tenant="tenant_015",
                quiet_shard="shard-02",
            )
        )
        assert nn_rep["attribution_count"] == 1
        assert nn_rep["attributions"][0]["culprit_tenant_id"] == "tenant_015"
    finally:
        seed_database(db)
        db.close()


def test_no_banned_prometheus_labels_in_source() -> None:
    """AST scan ensures no Prometheus metric definition registers banned high-cardinality labels."""
    for py_file in sorted((ENV_DIR / "app").glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in {"Counter", "Histogram", "Gauge", "Summary"}:
                    literals: list[str] = []
                    for arg in list(node.args) + [kw.value for kw in node.keywords]:
                        if isinstance(arg, ast.List | ast.Tuple):
                            for elt in arg.elts:
                                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                    literals.append(elt.value)
                    bad = [lbl for lbl in literals if lbl in BANNED_METRIC_LABELS]
                    assert bad == [], f"Banned Prometheus label(s) {bad} in {py_file.name}"
