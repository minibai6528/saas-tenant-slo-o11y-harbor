# SPDX-License-Identifier: MIT
"""Tenant-isolated W3C traceparent middleware and JSONL span emitter (M2 target)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUIRED_STAGES: tuple[str, ...] = (
    "gateway_ingress",
    "tenant_auth",
    "db_workload",
    "response_emit",
)


@dataclass
class TraceContext:
    trace_id: str
    root_span_id: str
    parent_span_id: str | None
    tenant_id: str
    trace_isolated: bool = False


def parse_traceparent(header: str | None) -> tuple[str, str] | None:
    """Parse W3C traceparent header (implement in M2)."""
    raise NotImplementedError("M2 parse_traceparent is not implemented in M1 baseline")


def format_traceparent(trace_id: str, span_id: str, flags: str = "01") -> str:
    """Format W3C traceparent header (implement in M2)."""
    raise NotImplementedError("M2 format_traceparent is not implemented in M1 baseline")


class TraceMiddleware:
    """Uninstrumented M1 placeholder for tenant-scoped W3C tracing."""

    def __init__(self, trace_path: str | Path | None = None) -> None:
        raw = trace_path or os.environ.get("SAAS_TRACE_JSONL_PATH", "/tmp/saas_spans.jsonl")
        self.trace_path = Path(raw)
        self.enabled = False

    def start_request_trace(
        self, tenant_id: str, incoming_traceparent: str | None = None
    ) -> TraceContext:
        raise NotImplementedError("M2 TraceMiddleware is not implemented in M1 baseline")

    def emit_request_spans(
        self,
        ctx: TraceContext,
        *,
        timestamp_iso: str,
        shard_id: str,
        tier: str,
        route: str,
        status_code: int,
        latency_ms: float,
        queue_wait_ms: float,
        db_duration_ms: float,
        raw_attributes: dict[str, Any],
        error_code: str | None = None,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("M2 span emission is not implemented in M1 baseline")

    def query_tenant_spans(self, tenant_id: str) -> list[dict[str, Any]]:
        raise NotImplementedError("M2 tenant trace query is not implemented in M1 baseline")

    def close(self) -> None:
        return None
