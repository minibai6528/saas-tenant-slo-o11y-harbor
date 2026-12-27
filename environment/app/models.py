# SPDX-License-Identifier: MIT
"""Pydantic schemas for multi-tenant SaaS API, telemetry spans, SLOs, and attribution."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TenantExecuteRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=64)
    tenant_id: str = Field(..., min_length=1, max_length=32)
    route: str = Field(..., min_length=1, max_length=64)
    method: str = Field(default="POST", min_length=3, max_length=8)
    payload_bytes: int = Field(default=512, ge=0, le=10_000_000)
    actor_email: str = Field(..., min_length=3, max_length=128)
    client_ip: str = Field(..., min_length=3, max_length=64)
    auth_header: str = Field(default="", max_length=160)
    api_key_header: str = Field(default="", max_length=160)
    simulated_db_ms: float | None = Field(default=None, ge=0.0, le=10_000.0)
    simulated_queue_ms: float | None = Field(default=None, ge=0.0, le=10_000.0)
    force_status: int | None = Field(default=None, ge=200, le=599)
    error_detail: str = Field(default="", max_length=512)
    occurred_at: datetime | None = None


class TenantExecuteResponse(BaseModel):
    request_id: str
    tenant_id: str
    shard_id: str
    tier: str
    route: str
    status_code: int
    quota_remaining: int
    latency_ms: float
    db_duration_ms: float
    queue_wait_ms: float
    result_checksum: str
    trace_id: str | None = None
    trace_isolated: bool = False


class TenantSummaryResponse(BaseModel):
    tenant_id: str
    tier: str
    shard_id: str
    slo_availability_bps: int
    slo_p95_ms: int
    quota_rpm: int
    total_requests: int
    error_requests: int


class TenantTraceListResponse(BaseModel):
    tenant_id: str
    span_count: int
    spans: list[dict[str, Any]]
