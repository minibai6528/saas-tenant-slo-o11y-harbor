# SPDX-License-Identifier: MIT
"""Deterministic seed=173081 synthetic multi-tenant SaaS dataset generator."""

from __future__ import annotations

import hashlib
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import DatabaseClient

DEFAULT_SEED = 173081
DEFAULT_TENANTS = 35
DEFAULT_REQUESTS = 3800
SHARDS: tuple[str, ...] = ("shard-01", "shard-02", "shard-03", "shard-04", "shard-05")
ROUTES: tuple[str, ...] = (
    "/v1/workspaces/query",
    "/v1/reports/export",
    "/v1/webhooks/dispatch",
    "/v1/usage/meter",
)
TIER_SPECS: dict[str, tuple[int, int, int]] = {
    "enterprise": (9990, 120, 600),
    "growth": (9950, 200, 350),
    "starter": (9900, 350, 180),
}
EPOCH_START = datetime(2026, 5, 1, 0, 0, 0, tzinfo=UTC)


def _synth_ip(rng: random.Random, idx: int) -> str:
    if idx % 9 == 0:
        return f"2001:db8:1730:{(idx % 64) + 1:x}::{rng.randint(10, 999):x}"
    prefix = ("192.0.2", "198.51.100", "203.0.113", "10.42.17")[idx % 4]
    return f"{prefix}.{rng.randint(1, 250)}"


def _build_tenants(n_tenants: int, seed: int) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for idx in range(1, n_tenants + 1):
        tid = f"tenant_{idx:03d}"
        shard_id = SHARDS[(idx - 1) % len(SHARDS)]
        tier = "enterprise" if idx % 5 == 0 else ("growth" if idx % 5 in {1, 2} else "starter")
        avail_bps, p95_ms, quota_rpm = TIER_SPECS[tier]
        admin_email = f"admin-{idx:03d}@tenant{idx:03d}.example.test"
        key_raw = f"saas_key_{hashlib.sha256(f'{tid}:{seed}'.encode()).hexdigest()[:24]}"
        key_hash = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()
        rows.append(
            (tid, tier, shard_id, avail_bps, p95_ms, quota_rpm, admin_email, key_hash, True)
        )
    return rows


def _choose_request_shape(
    rng: random.Random,
    req_idx: int,
    n_requests: int,
    tenants: list[tuple[Any, ...]],
) -> tuple[tuple[Any, ...], datetime, float, float, int]:
    """Generate deterministic traffic across 12 5-minute VirtualClock windows."""
    win_idx = (req_idx * 12) // max(1, n_requests)
    win_idx = min(11, max(0, win_idx))
    offset_sec = win_idx * 300 + rng.uniform(0.0, 299.0)
    occurred = EPOCH_START + timedelta(seconds=round(offset_sec, 2))

    # Injected noisy-neighbor bursts:
    # - shard-02 culprit tenant_007 during windows 4..6
    # - shard-04 culprit tenant_019 during windows 8..10
    culprit_a = next((t for t in tenants if t[0] == "tenant_007"), None)
    culprit_b = next((t for t in tenants if t[0] == "tenant_019"), None)

    if culprit_a is not None and 4 <= win_idx <= 6 and rng.random() < 0.24:
        tenant = culprit_a
        queue_ms = round(rng.uniform(35.0, 70.0), 2)
        db_ms = round(rng.uniform(45.0, 85.0), 2)
        status = 504 if rng.random() < 0.08 else 200
        return tenant, occurred, queue_ms, db_ms, status

    if culprit_b is not None and 8 <= win_idx <= 10 and rng.random() < 0.24:
        tenant = culprit_b
        queue_ms = round(rng.uniform(40.0, 75.0), 2)
        db_ms = round(rng.uniform(48.0, 90.0), 2)
        status = 500 if rng.random() < 0.09 else 200
        return tenant, occurred, queue_ms, db_ms, status

    tenant = tenants[rng.randrange(len(tenants))]
    shard_id = tenant[2]
    queue_ms = round(rng.uniform(3.0, 12.0), 2)
    db_ms = round(rng.uniform(12.0, 44.0), 2)
    status = 200

    # Victim tenants co-located on busy shards suffer shared-pool queue inflation.
    if culprit_a is not None and shard_id == culprit_a[2] and 4 <= win_idx <= 6:
        queue_ms = round(rng.uniform(115.0, 240.0), 2)
        if rng.random() < 0.06:
            status = 504
    elif culprit_b is not None and shard_id == culprit_b[2] and 8 <= win_idx <= 10:
        queue_ms = round(rng.uniform(125.0, 265.0), 2)
        if rng.random() < 0.07:
            status = 500
    elif rng.random() < 0.006:
        status = 500

    return tenant, occurred, queue_ms, db_ms, status


def _build_requests(
    rng: random.Random,
    seed: int,
    n_requests: int,
    tenants: list[tuple[Any, ...]],
) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for idx in range(1, n_requests + 1):
        tenant, occurred, queue_ms, db_ms, status = _choose_request_shape(
            rng, idx - 1, n_requests, tenants
        )
        tid, tier, shard_id = tenant[0], tenant[1], tenant[2]
        route = ROUTES[rng.randrange(len(ROUTES))]
        method = "GET" if route == "/v1/workspaces/query" else "POST"
        payload_bytes = rng.randint(128, 16384)
        latency_ms = round(queue_ms + db_ms + rng.uniform(2.0, 6.0), 2)
        actor_email = f"ops-{(idx % 12) + 1:02d}@{tid.replace('_', '')}.example.test"
        client_ip = _synth_ip(rng, idx)
        tok_hex = hashlib.sha256(f"{seed}:tok:{idx}".encode()).hexdigest()[:24]
        key_hex = hashlib.sha256(f"{seed}:key:{tid}".encode()).hexdigest()[:24]
        auth_header = f"Bearer tnt_tok_{tok_hex}"
        api_key_header = f"saas_key_{key_hex}"
        error_detail = ""
        if status >= 500:
            error_detail = (
                f"upstream timeout for {actor_email} from {client_ip} "
                f"using {api_key_header} ({auth_header})"
            )
        rows.append(
            (
                f"req_{seed}_{idx:04d}",
                tid,
                shard_id,
                tier,
                route,
                method,
                status,
                f"{latency_ms:.2f}",
                f"{queue_ms:.2f}",
                f"{db_ms:.2f}",
                payload_bytes,
                actor_email,
                client_ip,
                auth_header,
                api_key_header,
                error_detail,
                occurred.isoformat(),
            )
        )
    return rows


def compute_dataset_sha256(db: DatabaseClient) -> str:
    """Compute canonical deterministic SHA-256 over sorted tenants and saas_requests."""
    hasher = hashlib.sha256()
    with db.cursor(commit=False) as cur:
        cur.execute(
            "SELECT tenant_id, tier, shard_id, slo_availability_bps, slo_p95_ms, "
            "quota_rpm, admin_email, api_key_hash, active "
            "FROM tenants ORDER BY tenant_id"
        )
        for row in cur.fetchall():
            hasher.update(("|".join(str(x) for x in row) + "\n").encode("utf-8"))
        cur.execute(
            "SELECT request_id, tenant_id, shard_id, tier, route, method, status_code, "
            "latency_ms, queue_wait_ms, db_duration_ms, payload_bytes, actor_email, "
            "client_ip, auth_header, api_key_header, error_detail, occurred_at "
            "FROM saas_requests ORDER BY request_id"
        )
        for row in cur.fetchall():
            hasher.update(("|".join(str(x) for x in row) + "\n").encode("utf-8"))
    return hasher.hexdigest()


def seed_database(
    db: DatabaseClient,
    *,
    seed: int = DEFAULT_SEED,
    n_tenants: int = DEFAULT_TENANTS,
    n_requests: int = DEFAULT_REQUESTS,
) -> dict[str, Any]:
    """Reset tables and deterministically populate synthetic multi-tenant SaaS data."""
    db.apply_migrations()
    rng = random.Random(seed)
    tenants = _build_tenants(n_tenants, seed)
    requests = _build_requests(rng, seed, n_requests, tenants)

    with db.cursor(commit=True) as cur:
        cur.execute("TRUNCATE TABLE quota_usage, saas_requests, tenants RESTART IDENTITY CASCADE")
        cur.executemany(
            "INSERT INTO tenants (tenant_id, tier, shard_id, slo_availability_bps, "
            "slo_p95_ms, quota_rpm, admin_email, api_key_hash, active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            tenants,
        )
        cur.executemany(
            "INSERT INTO saas_requests (request_id, tenant_id, shard_id, tier, route, "
            "method, status_code, latency_ms, queue_wait_ms, db_duration_ms, payload_bytes, "
            "actor_email, client_ip, auth_header, api_key_header, error_detail, occurred_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            requests,
        )

    digest = compute_dataset_sha256(db)
    return {
        "seed": seed,
        "tenants": n_tenants,
        "requests": n_requests,
        "sha256": digest,
    }
