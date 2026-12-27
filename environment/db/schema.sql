-- SPDX-License-Identifier: MIT
-- Canonical schema snapshot matching environment/db/migrations/001_initial_schema.sql.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(32) PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id VARCHAR(32) PRIMARY KEY,
    tier VARCHAR(16) NOT NULL,
    shard_id VARCHAR(16) NOT NULL,
    slo_availability_bps INTEGER NOT NULL,
    slo_p95_ms INTEGER NOT NULL,
    quota_rpm INTEGER NOT NULL,
    admin_email VARCHAR(128) NOT NULL,
    api_key_hash VARCHAR(64) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS saas_requests (
    request_id VARCHAR(40) PRIMARY KEY,
    tenant_id VARCHAR(32) NOT NULL REFERENCES tenants(tenant_id),
    shard_id VARCHAR(16) NOT NULL,
    tier VARCHAR(16) NOT NULL,
    route VARCHAR(64) NOT NULL,
    method VARCHAR(8) NOT NULL,
    status_code INTEGER NOT NULL,
    latency_ms NUMERIC(10, 2) NOT NULL,
    queue_wait_ms NUMERIC(10, 2) NOT NULL,
    db_duration_ms NUMERIC(10, 2) NOT NULL,
    payload_bytes INTEGER NOT NULL,
    actor_email VARCHAR(128) NOT NULL,
    client_ip VARCHAR(64) NOT NULL,
    auth_header VARCHAR(128) NOT NULL,
    api_key_header VARCHAR(128) NOT NULL,
    error_detail TEXT NOT NULL DEFAULT '',
    occurred_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_usage (
    tenant_id VARCHAR(32) NOT NULL REFERENCES tenants(tenant_id),
    window_bucket VARCHAR(32) NOT NULL,
    request_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, window_bucket)
);

CREATE INDEX IF NOT EXISTS idx_saas_requests_tenant_ts
    ON saas_requests (tenant_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_saas_requests_shard_ts
    ON saas_requests (shard_id, occurred_at DESC);
