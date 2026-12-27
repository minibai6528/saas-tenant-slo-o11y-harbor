# SPDX-License-Identifier: MIT
"""Pure-Python PostgreSQL 16 client built on BSD-3-Clause pg8000."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pg8000.dbapi

DEFAULT_DATABASE_URL = "postgresql://saas_o11y:saas_offline_dev@db:5432/saas_slo_lab"
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db" / "migrations"


class DatabaseClient:
    """Thin offline PostgreSQL 16 wrapper using pure-Python pg8000."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
        self._conn: Any = None

    def _connect(self) -> Any:
        if self._conn is not None:
            return self._conn
        parsed = urlparse(self.database_url)
        self._conn = pg8000.dbapi.connect(
            user=parsed.username or "saas_o11y",
            password=parsed.password or "saas_offline_dev",
            host=parsed.hostname or "db",
            port=parsed.port or 5432,
            database=(parsed.path or "/saas_slo_lab").lstrip("/"),
        )
        return self._conn

    @contextmanager
    def cursor(self, *, commit: bool = True) -> Iterator[Any]:
        conn = self._connect()
        cur = conn.cursor()
        try:
            yield cur
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    def apply_migrations(self) -> list[str]:
        applied: list[str] = []
        sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for sql_file in sql_files:
            version = sql_file.stem
            lines = [
                ln
                for ln in sql_file.read_text(encoding="utf-8").splitlines()
                if not ln.lstrip().startswith("--")
            ]
            statements = [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
            with self.cursor(commit=True) as cur:
                for stmt in statements:
                    cur.execute(stmt)
                cur.execute(
                    "INSERT INTO schema_migrations (version, applied_at) "
                    "VALUES (%s, %s) ON CONFLICT (version) DO NOTHING",
                    (version, "2026-05-01T00:00:00+00:00"),
                )
            applied.append(version)
        return applied

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None
