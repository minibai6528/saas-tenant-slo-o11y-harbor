# SPDX-License-Identifier: MIT
"""Pure-stdlib ASGI caller, Prometheus parser, PII/token leak detector, and DB loader."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from typing import Any

from app.db import DatabaseClient
from app.models import TenantExecuteRequest

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"
)
_IPV6_RE = re.compile(
    r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])"
)
_TOKEN_RE = re.compile(r"\b(?:saas_key|tnt_tok)_[A-Za-z0-9_\-]{8,}\b")
_RAW_BEARER_RE = re.compile(r"(?i)\bBearer\s+(?!sha256:[0-9a-f]{12}\b)[A-Za-z0-9._\-]{8,}")
_PROM_LINE_RE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([^\s]+)")
_PROM_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"\\])*)"')


def asgi_request(
    app: Any,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Invoke a FastAPI ASGI app directly with pure stdlib (zero third-party HTTP clients)."""
    body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    req_headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        req_headers.append((b"content-type", b"application/json"))
    for key, val in (headers or {}).items():
        req_headers.append((key.lower().encode("latin-1"), val.encode("latin-1")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }

    sent_body = False
    status_code = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            for k, v in message.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(app(scope, receive, send))
    return status_code, resp_headers, b"".join(chunks)


def parse_prometheus_text(text: str) -> dict[str, Any]:
    """Parse Prometheus exposition format into series counts, metrics, and label sets."""
    series_count = 0
    metrics: dict[str, list[tuple[dict[str, str], float]]] = {}
    all_label_names: set[str] = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PROM_LINE_RE.match(line)
        if not match:
            continue
        metric_name, labels_str, val_str = match.groups()
        labels: dict[str, str] = {}
        if labels_str:
            for lk, lv in _PROM_LABEL_RE.findall(labels_str):
                labels[lk] = lv
                all_label_names.add(lk)
        try:
            val = float(val_str)
        except ValueError:
            val = 0.0
        metrics.setdefault(metric_name, []).append((labels, val))
        series_count += 1

    return {
        "series_count": series_count,
        "metrics": metrics,
        "label_names": all_label_names,
    }


def find_raw_sensitive_leaks(text: str) -> list[str]:
    """Return any raw emails, IPv4/IPv6 addresses, or unredacted tenant tokens found in text."""
    leaks: list[str] = []
    leaks.extend(_EMAIL_RE.findall(text))
    leaks.extend(_TOKEN_RE.findall(text))
    leaks.extend(_RAW_BEARER_RE.findall(text))
    leaks.extend(_IPV4_RE.findall(text))
    for cand in _IPV6_RE.findall(text):
        try:
            ipaddress.IPv6Address(cand)
            leaks.append(cand)
        except ValueError:
            continue
    return leaks


def load_seeded_requests(
    db: DatabaseClient, limit: int | None = None
) -> list[TenantExecuteRequest]:
    """Fetch canonical TenantExecuteRequest records from PostgreSQL saas_requests."""
    sql = (
        "SELECT request_id, tenant_id, route, method, payload_bytes, actor_email, "
        "client_ip, auth_header, api_key_header, db_duration_ms, queue_wait_ms, "
        "status_code, error_detail, occurred_at "
        "FROM saas_requests ORDER BY request_id"
    )
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    with db.cursor(commit=False) as cur:
        cur.execute(sql)
        rows = cur.fetchall()
    return [
        TenantExecuteRequest(
            request_id=str(r[0]),
            tenant_id=str(r[1]),
            route=str(r[2]),
            method=str(r[3]),
            payload_bytes=int(r[4]),
            actor_email=str(r[5]),
            client_ip=str(r[6]),
            auth_header=str(r[7]),
            api_key_header=str(r[8]),
            simulated_db_ms=float(r[9]),
            simulated_queue_ms=float(r[10]),
            force_status=int(r[11]) if int(r[11]) >= 500 else None,
            error_detail=str(r[12]),
            occurred_at=r[13],
        )
        for r in rows
    ]


def load_seeded_event_dicts(db: DatabaseClient) -> list[dict[str, Any]]:
    """Fetch all 3,800 seeded requests as flat dicts for SLO and noisy-neighbor analysis."""
    with db.cursor(commit=False) as cur:
        cur.execute(
            "SELECT request_id, tenant_id, shard_id, tier, route, status_code, "
            "latency_ms, queue_wait_ms, db_duration_ms, occurred_at "
            "FROM saas_requests ORDER BY occurred_at, request_id"
        )
        rows = cur.fetchall()
    return [
        {
            "request_id": str(r[0]),
            "tenant_id": str(r[1]),
            "shard_id": str(r[2]),
            "tier": str(r[3]),
            "route": str(r[4]),
            "status_code": int(r[5]),
            "duration_ms": float(r[6]),
            "latency_ms": float(r[6]),
            "queue_wait_ms": float(r[7]),
            "db_duration_ms": float(r[8]),
            "timestamp": r[9].isoformat(),
            "stage": "gateway_ingress",
            "status": "error" if int(r[5]) >= 500 else "ok",
        }
        for r in rows
    ]
