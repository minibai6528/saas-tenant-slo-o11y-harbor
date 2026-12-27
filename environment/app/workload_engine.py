# SPDX-License-Identifier: MIT
"""Frozen V1 multi-tenant workload and quota execution engine."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from app.clock import VirtualClock
from app.models import TenantExecuteRequest, TenantExecuteResponse

ROUTE_BASE_DB_MS: dict[str, float] = {
    "/v1/workspaces/query": 18.0,
    "/v1/reports/export": 42.0,
    "/v1/webhooks/dispatch": 24.0,
    "/v1/usage/meter": 11.0,
}


@dataclass(frozen=True)
class TenantMetadata:
    tenant_id: str
    tier: str
    shard_id: str
    slo_availability_bps: int
    slo_p95_ms: int
    quota_rpm: int
    active: bool


@dataclass(frozen=True)
class WorkloadResult:
    tenant: TenantMetadata
    response: TenantExecuteResponse
    error_code: str | None = None


def compute_result_checksum(req: TenantExecuteRequest, shard_id: str, status_code: int) -> str:
    """Deterministic business checksum preserved 100% across V1 and instrumented runs."""
    raw = (
        f"{req.request_id}|{req.tenant_id}|{shard_id}|"
        f"{req.route}|{req.payload_bytes}|{status_code}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class WorkloadEngine:
    """Executes V1 tenant lookup, minute-bucket quota accounting, and deterministic workload."""

    def __init__(self, db: Any, clock: VirtualClock) -> None:
        self.db = db
        self.clock = clock

    def fetch_tenant(self, tenant_id: str) -> TenantMetadata | None:
        with self.db.cursor(commit=False) as cur:
            cur.execute(
                "SELECT tenant_id, tier, shard_id, slo_availability_bps, slo_p95_ms, "
                "quota_rpm, active FROM tenants WHERE tenant_id = %s",
                (tenant_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return TenantMetadata(
            tenant_id=str(row[0]),
            tier=str(row[1]),
            shard_id=str(row[2]),
            slo_availability_bps=int(row[3]),
            slo_p95_ms=int(row[4]),
            quota_rpm=int(row[5]),
            active=bool(row[6]),
        )

    def execute(
        self,
        req: TenantExecuteRequest,
        *,
        extra_db_ms: float = 0.0,
        inject_db_error: bool = False,
    ) -> WorkloadResult:
        tenant = self.fetch_tenant(req.tenant_id)
        if tenant is None or not tenant.active:
            raise KeyError(f"Unknown or inactive tenant: {req.tenant_id}")

        event_dt = req.occurred_at or self.clock.now()
        window_bucket = event_dt.strftime("%Y-%m-%dT%H:%M")

        with self.db.cursor(commit=True) as cur:
            cur.execute(
                "INSERT INTO quota_usage (tenant_id, window_bucket, request_count) "
                "VALUES (%s, %s, 1) "
                "ON CONFLICT (tenant_id, window_bucket) "
                "DO UPDATE SET request_count = quota_usage.request_count + 1 "
                "RETURNING request_count",
                (tenant.tenant_id, window_bucket),
            )
            used_row = cur.fetchone()
        used = int(used_row[0]) if used_row is not None else 1

        quota_remaining = max(0, tenant.quota_rpm - used)
        error_code: str | None = None
        if inject_db_error:
            status_code = 500
            error_code = "db_error"
        elif req.force_status is not None:
            status_code = int(req.force_status)
            if status_code >= 500:
                error_code = f"http_{status_code}"
        elif used > tenant.quota_rpm:
            status_code = 429
            error_code = "quota_exceeded"
        else:
            status_code = 200

        base_db = (
            float(req.simulated_db_ms)
            if req.simulated_db_ms is not None
            else ROUTE_BASE_DB_MS.get(req.route, 20.0) + (req.payload_bytes % 97) * 0.1
        )
        db_ms = round(base_db + max(0.0, float(extra_db_ms)), 2)
        queue_ms = round(
            float(req.simulated_queue_ms)
            if req.simulated_queue_ms is not None
            else 4.0 + (req.payload_bytes % 17) * 0.25,
            2,
        )
        latency_ms = round(db_ms + queue_ms + 3.5, 2)
        checksum = compute_result_checksum(req, tenant.shard_id, status_code)

        resp = TenantExecuteResponse(
            request_id=req.request_id,
            tenant_id=tenant.tenant_id,
            shard_id=tenant.shard_id,
            tier=tenant.tier,
            route=req.route,
            status_code=status_code,
            quota_remaining=quota_remaining,
            latency_ms=latency_ms,
            db_duration_ms=db_ms,
            queue_wait_ms=queue_ms,
            result_checksum=checksum,
            trace_id=None,
            trace_isolated=False,
        )
        return WorkloadResult(tenant=tenant, response=resp, error_code=error_code)
