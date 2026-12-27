# SPDX-License-Identifier: MIT
"""Multi-tenant SaaS FastAPI service and request execution pipeline (M1 baseline)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response

from app.clock import VirtualClock
from app.db import DatabaseClient
from app.metrics_guard import MetricsGuard
from app.models import (
    TenantExecuteRequest,
    TenantExecuteResponse,
    TenantSummaryResponse,
)
from app.slo_budget import compute_tenant_slo_budget
from app.trace_middleware import TraceMiddleware
from app.workload_engine import WorkloadEngine


def parse_fault_header(fault_header: str | None) -> tuple[float, bool]:
    """Parse optional X-Tenant-Fault-Mode header (e.g. db_slow_ms:150 or db_error)."""
    if not fault_header:
        return 0.0, False
    raw = fault_header.strip().lower()
    if raw == "db_error":
        return 0.0, True
    if raw.startswith("db_slow_ms:"):
        try:
            return max(0.0, float(raw.split(":", 1)[1])), False
        except ValueError:
            return 0.0, False
    return 0.0, False


class TenantServicePipeline:
    """Orchestrates V1 multi-tenant request execution (observability unimplemented in M1)."""

    def __init__(
        self,
        db: Any,
        clock: VirtualClock | None = None,
        tracer: TraceMiddleware | None = None,
        metrics: MetricsGuard | None = None,
    ) -> None:
        self.db = db
        self.clock = clock or VirtualClock()
        self.tracer = tracer or TraceMiddleware()
        self.metrics = metrics or MetricsGuard()
        self.engine = WorkloadEngine(self.db, self.clock)

    def execute_request(
        self,
        req: TenantExecuteRequest,
        *,
        incoming_traceparent: str | None = None,
        fault_mode: str | None = None,
    ) -> tuple[TenantExecuteResponse, str | None]:
        extra_db_ms, inject_db_error = parse_fault_header(fault_mode)
        result = self.engine.execute(
            req,
            extra_db_ms=extra_db_ms,
            inject_db_error=inject_db_error,
        )
        return result.response, None

    def get_tenant_summary(self, tenant_id: str) -> TenantSummaryResponse | None:
        tenant = self.engine.fetch_tenant(tenant_id)
        if tenant is None:
            return None
        with self.db.cursor(commit=False) as cur:
            cur.execute(
                "SELECT COUNT(*), SUM(CASE WHEN status_code >= 500 THEN 1 ELSE 0 END) "
                "FROM saas_requests WHERE tenant_id = %s",
                (tenant_id,),
            )
            row = cur.fetchone()
        total = int(row[0]) if row and row[0] is not None else 0
        errors = int(row[1]) if row and row[1] is not None else 0
        return TenantSummaryResponse(
            tenant_id=tenant.tenant_id,
            tier=tenant.tier,
            shard_id=tenant.shard_id,
            slo_availability_bps=tenant.slo_availability_bps,
            slo_p95_ms=tenant.slo_p95_ms,
            quota_rpm=tenant.quota_rpm,
            total_requests=total,
            error_requests=errors,
        )

    def build_slo_report(self) -> dict[str, Any]:
        with self.db.cursor(commit=False) as cur:
            cur.execute(
                "SELECT tenant_id, tier, shard_id, slo_availability_bps, slo_p95_ms "
                "FROM tenants WHERE active = TRUE ORDER BY tenant_id"
            )
            tenants = cur.fetchall()
            cur.execute(
                "SELECT tenant_id, status_code, latency_ms FROM saas_requests ORDER BY request_id"
            )
            req_rows = cur.fetchall()

        per_tenant: dict[str, tuple[int, int, list[Decimal]]] = {}
        for tid, status_code, lat in req_rows:
            tot, err, lats = per_tenant.get(str(tid), (0, 0, []))
            tot += 1
            if int(status_code) >= 500:
                err += 1
            lats.append(Decimal(str(lat)))
            per_tenant[str(tid)] = (tot, err, lats)

        entries: list[dict[str, Any]] = []
        for tid, tier, shard_id, avail_bps, p95_ms in tenants:
            tot, err, lats = per_tenant.get(str(tid), (0, 0, []))
            status = compute_tenant_slo_budget(
                str(tid),
                int(avail_bps),
                int(p95_ms),
                tot,
                err,
                lats,
            )
            status["tier"] = str(tier)
            status["shard_id"] = str(shard_id)
            entries.append(status)
        return {"tenant_count": len(entries), "tenants": entries}


def create_app(
    *,
    db: Any | None = None,
    clock: VirtualClock | None = None,
    trace_path: str | Path | None = None,
    tracer: TraceMiddleware | None = None,
    metrics: MetricsGuard | None = None,
) -> FastAPI:
    """Construct the FastAPI multi-tenant SaaS application."""
    service_db = db or DatabaseClient()
    service_clock = clock or VirtualClock()
    service_tracer = tracer or TraceMiddleware(trace_path=trace_path)
    service_metrics = metrics or MetricsGuard()
    pipeline = TenantServicePipeline(
        db=service_db,
        clock=service_clock,
        tracer=service_tracer,
        metrics=service_metrics,
    )

    api = FastAPI(title="SaaS Multi-Tenant SLO API", version="1.0.0")
    api.state.db = service_db
    api.state.clock = service_clock
    api.state.tracer = service_tracer
    api.state.metrics = service_metrics
    api.state.pipeline = pipeline

    @api.get("/v1/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "saas-tenant-api",
            "clock_iso": service_clock.now_iso(),
        }

    @api.post("/v1/requests/execute", response_model=TenantExecuteResponse)
    def execute_request(
        req: TenantExecuteRequest,
        response: Response,
        traceparent: str | None = Header(default=None),
        x_tenant_fault_mode: str | None = Header(default=None),
    ) -> TenantExecuteResponse:
        try:
            result, out_tp = pipeline.execute_request(
                req,
                incoming_traceparent=traceparent,
                fault_mode=x_tenant_fault_mode,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if out_tp is not None:
            response.headers["traceparent"] = out_tp
        if result.trace_isolated:
            response.headers["X-Trace-Isolation-Rotated"] = "true"
        return result

    @api.get("/v1/tenants/{tenant_id}/summary", response_model=TenantSummaryResponse)
    def tenant_summary(tenant_id: str) -> TenantSummaryResponse:
        summary = pipeline.get_tenant_summary(tenant_id)
        if summary is None:
            raise HTTPException(status_code=404, detail=f"Tenant not found: {tenant_id}")
        return summary

    @api.get("/v1/tenants/{tenant_id}/traces")
    def tenant_traces(tenant_id: str) -> dict[str, Any]:
        try:
            spans = service_tracer.query_tenant_spans(tenant_id)
        except NotImplementedError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return {"tenant_id": tenant_id, "span_count": len(spans), "spans": spans}

    @api.get("/metrics")
    def metrics_endpoint() -> Response:
        try:
            body = service_metrics.render_prometheus()
        except NotImplementedError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")

    @api.get("/v1/slo/report")
    def slo_report() -> dict[str, Any]:
        try:
            return pipeline.build_slo_report()
        except NotImplementedError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc

    return api


app = create_app()
