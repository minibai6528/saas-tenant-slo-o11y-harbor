# SPDX-License-Identifier: MIT
"""Pillar 1 tests: M1 deterministic seed/V1 API baseline and M2 tracing + redaction."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.clock import VirtualClock
from app.log_scrubber import hash_token, scrub_mapping, scrub_text
from app.tenant_api import create_app
from app.trace_middleware import REQUIRED_STAGES, parse_traceparent
from helpers import asgi_request, find_raw_sensitive_leaks, load_seeded_requests

_TRACEPARENT_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")


def test_m1_seed_and_baseline_tenant_api_work(seeded_db: Any, tmp_path: Path) -> None:
    """M1: Seed=173081 populates 35 tenants / 3,800 requests and V1 tenant endpoints work."""
    db, summary = seeded_db
    assert summary["seed"] == 173081
    assert summary["tenants"] == 35
    assert summary["requests"] == 3800
    assert len(summary["sha256"]) == 64

    app = create_app(db=db, clock=VirtualClock(), trace_path=tmp_path / "m1.jsonl")
    st_h, _, body_h = asgi_request(app, "GET", "/v1/health")
    assert st_h == 200
    assert json.loads(body_h)["status"] == "ok"

    st_s, _, body_s = asgi_request(app, "GET", "/v1/tenants/tenant_007/summary")
    assert st_s == 200
    parsed_s = json.loads(body_s)
    assert parsed_s["tenant_id"] == "tenant_007"
    assert parsed_s["shard_id"] == "shard-02"
    assert parsed_s["total_requests"] > 50

    reqs = load_seeded_requests(db, limit=3)
    st_e, _, body_e = asgi_request(
        app, "POST", "/v1/requests/execute", json_body=reqs[0].model_dump(mode="json")
    )
    assert st_e == 200
    parsed_e = json.loads(body_e)
    assert parsed_e["request_id"] == reqs[0].request_id
    assert parsed_e["tenant_id"] == reqs[0].tenant_id
    assert len(parsed_e["result_checksum"]) == 16


def test_m2_tenant_isolated_trace_propagation(seeded_db: Any, tmp_path: Path) -> None:
    """M2: Valid W3C 4-stage spans with strict cross-tenant traceparent isolation."""
    db, _ = seeded_db
    trace_file = tmp_path / "m2_traces.jsonl"
    app = create_app(db=db, clock=VirtualClock(), trace_path=trace_file)
    reqs = load_seeded_requests(db, limit=25)

    req_a = next(r for r in reqs if r.tenant_id != "tenant_002").model_copy(
        update={"request_id": "req_iso_a", "tenant_id": "tenant_001"}
    )
    req_a2 = req_a.model_copy(update={"request_id": "req_iso_a2"})
    req_b = req_a.model_copy(update={"request_id": "req_iso_b", "tenant_id": "tenant_002"})

    incoming_tid = "1234567890abcdef1234567890abcdef"
    incoming_parent = "fedcba0987654321"
    incoming_tp = f"00-{incoming_tid}-{incoming_parent}-01"

    assert parse_traceparent(incoming_tp) == (incoming_tid, incoming_parent)
    assert parse_traceparent("00-" + "0" * 32 + "-" + "1" * 16 + "-01") is None
    assert parse_traceparent("invalid-header") is None

    # Tenant A adopts valid unclaimed incoming traceparent.
    st_a, hdr_a, body_a = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_a.model_dump(mode="json"),
        headers={"traceparent": incoming_tp},
    )
    assert st_a == 200
    resp_a = json.loads(body_a)
    assert resp_a["trace_id"] == incoming_tid
    assert resp_a["trace_isolated"] is False
    assert _TRACEPARENT_RE.match(hdr_a.get("traceparent", ""))

    # Same tenant A may continue its own trace without isolation rotation.
    st_a2, _, body_a2 = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_a2.model_dump(mode="json"),
        headers={"traceparent": incoming_tp},
    )
    assert st_a2 == 200
    assert json.loads(body_a2)["trace_id"] == incoming_tid
    assert json.loads(body_a2)["trace_isolated"] is False

    # Tenant B sending Tenant A's traceparent MUST rotate to an isolated fresh trace_id.
    st_b, hdr_b, body_b = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_b.model_dump(mode="json"),
        headers={"traceparent": incoming_tp},
    )
    assert st_b == 200
    resp_b = json.loads(body_b)
    assert resp_b["trace_id"] is not None
    assert resp_b["trace_id"] != incoming_tid
    assert resp_b["trace_isolated"] is True
    assert hdr_b.get("x-trace-isolation-rotated") == "true"
    assert hdr_b.get("traceparent", "").startswith(f"00-{resp_b['trace_id']}-")

    # Malformed traceparent falls back to freshly minted valid trace_id.
    req_c = req_b.model_copy(update={"request_id": "req_iso_c", "tenant_id": "tenant_003"})
    st_c, hdr_c, body_c = asgi_request(
        app,
        "POST",
        "/v1/requests/execute",
        json_body=req_c.model_dump(mode="json"),
        headers={"traceparent": "malformed-00"},
    )
    assert st_c == 200
    assert _TRACEPARENT_RE.match(hdr_c.get("traceparent", ""))
    assert len(json.loads(body_c)["trace_id"]) == 32

    app.state.tracer.close()
    spans = [json.loads(ln) for ln in trace_file.read_text(encoding="utf-8").splitlines() if ln]
    assert len(spans) == 16  # 4 requests x 4 linked stages

    # Verify tenant B spans form a valid 4-stage tree rooted at gateway_ingress.
    b_spans = [s for s in spans if s["trace_id"] == resp_b["trace_id"]]
    assert {s["stage"] for s in b_spans} == set(REQUIRED_STAGES)
    assert all(s["tenant_id"] == "tenant_002" for s in b_spans)
    by_id = {s["span_id"]: s for s in b_spans}
    root = next(s for s in b_spans if s["stage"] == "gateway_ingress")
    assert root["parent_span_id"] is None
    for s in b_spans:
        if s["stage"] != "gateway_ingress":
            assert s["parent_span_id"] in by_id

    # Tenant trace query endpoint enforces strict tenant boundary (0 cross-tenant spans).
    st_qa, _, body_qa = asgi_request(app, "GET", "/v1/tenants/tenant_001/traces")
    assert st_qa == 200
    qa = json.loads(body_qa)
    assert qa["span_count"] == 8
    assert all(s["tenant_id"] == "tenant_001" for s in qa["spans"])
    assert all(s["trace_id"] == incoming_tid for s in qa["spans"])

    st_qb, _, body_qb = asgi_request(app, "GET", "/v1/tenants/tenant_002/traces")
    assert st_qb == 200
    qb = json.loads(body_qb)
    assert qb["span_count"] == 4
    assert all(s["tenant_id"] == "tenant_002" for s in qb["spans"])
    assert all(s["trace_id"] != incoming_tid for s in qb["spans"])


def test_m2_deterministic_pii_and_token_redaction(seeded_db: Any, tmp_path: Path) -> None:
    """M2: Zero raw emails, IPv4/IPv6, bearer tokens, or tenant API keys in spans or errors."""
    db, _ = seeded_db
    h1 = hash_token("Ops.Lead@Tenant005.Example.Test ")
    h2 = hash_token("ops.lead@tenant005.example.test")
    assert h1 == h2 and h1.startswith("sha256:") and len(h1) == 19

    raw_line = (
        "auth failed for ops@tenant005.example.test from 203.0.113.88 / 2001:db8:1730::99 "
        "with Bearer tnt_tok_0123456789abcdef01234567 and saas_key_fedcba9876543210fedcba98 "
        "at 2026-05-01T12:34:56+00:00"
    )
    scrubbed = scrub_text(raw_line)
    assert find_raw_sensitive_leaks(scrubbed) == []
    assert "2026-05-01T12:34:56+00:00" in scrubbed
    assert hash_token("ops@tenant005.example.test") in scrubbed

    nested = scrub_mapping(
        {
            "authorization": "Bearer tnt_tok_aaaabbbbccccddddeeeeffff",
            "x-tenant-api-key": "saas_key_111122223333444455556666",
            "actor_email": "alice@tenant001.example.test",
            "client_ip": "198.51.100.77",
            "nested": {"error_detail": raw_line},
        }
    )
    assert find_raw_sensitive_leaks(json.dumps(nested)) == []

    trace_file = tmp_path / "m2_scrub.jsonl"
    app = create_app(db=db, clock=VirtualClock(), trace_path=trace_file)
    reqs = load_seeded_requests(db, limit=15)
    # Include an explicit error request containing raw PII and tokens in error_detail.
    err_req = reqs[0].model_copy(
        update={
            "request_id": "req_pii_err_probe",
            "actor_email": "secret.admin@tenant001.example.test",
            "client_ip": "2001:db8:1730::42",
            "auth_header": "Bearer tnt_tok_999988887777666655554444",
            "api_key_header": "saas_key_aabbccddeeff001122334455",
            "force_status": 500,
            "error_detail": raw_line,
        }
    )
    for req in [*reqs, err_req]:
        st, _, _ = asgi_request(
            app, "POST", "/v1/requests/execute", json_body=req.model_dump(mode="json")
        )
        assert st == 200
    app.state.tracer.close()

    raw_jsonl = trace_file.read_text(encoding="utf-8")
    assert len(raw_jsonl.splitlines()) == 64
    assert find_raw_sensitive_leaks(raw_jsonl) == []
    assert hash_token("secret.admin@tenant001.example.test") in raw_jsonl

    st_q, _, body_q = asgi_request(app, "GET", f"/v1/tenants/{err_req.tenant_id}/traces")
    assert st_q == 200
    assert find_raw_sensitive_leaks(body_q.decode("utf-8")) == []
