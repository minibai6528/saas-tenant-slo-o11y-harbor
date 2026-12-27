# SPDX-License-Identifier: MIT
"""Shared pytest fixtures for offline PostgreSQL 16 verification."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ENV_DIR = Path(os.environ.get("HARBOR_ENV_DIR", "/workspace/environment")).resolve()
TESTS_DIR = Path(__file__).resolve().parent
for p in (str(ENV_DIR), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.db import DatabaseClient  # noqa: E402
from fixtures.seed_synthetic import (  # noqa: E402
    DEFAULT_SEED,
    compute_dataset_sha256,
    seed_database,
)


@pytest.fixture(scope="session")
def seeded_db() -> Iterator[tuple[DatabaseClient, dict[str, Any]]]:
    """Provide a PostgreSQL 16 client seeded deterministically with seed=173081."""
    db = DatabaseClient()
    reuse = os.environ.get("SAAS_REUSE_SEEDED_DB") == "1"
    summary: dict[str, Any] | None = None
    if reuse:
        try:
            with db.cursor(commit=False) as cur:
                cur.execute("SELECT COUNT(*) FROM tenants")
                t_cnt = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM saas_requests")
                r_cnt = int(cur.fetchone()[0])
            if t_cnt == 35 and r_cnt == 3800:
                with db.cursor(commit=True) as cur:
                    cur.execute("TRUNCATE TABLE quota_usage")
                summary = {
                    "seed": DEFAULT_SEED,
                    "tenants": t_cnt,
                    "requests": r_cnt,
                    "sha256": compute_dataset_sha256(db),
                }
        except Exception:
            summary = None
    if summary is None:
        summary = seed_database(db, seed=DEFAULT_SEED)
    try:
        yield db, summary
    finally:
        db.close()
