# SPDX-License-Identifier: MIT
"""Tenant-scoped trace triage library and CLI (M4 target)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any


def summarize_trace(
    spans: Sequence[dict[str, Any]],
    trace_id: str,
    *,
    expected_tenant_id: str | None = None,
) -> dict[str, Any]:
    """Summarize slowest/failing stages and cross-tenant linkage for a trace_id (M4)."""
    raise NotImplementedError("M4 summarize_trace is not implemented in M1 baseline")


def triage_file(
    spans_path: str | Path,
    *,
    tenant_id: str | None = None,
    trace_id: str | None = None,
    failing_only: bool = False,
    top: int | None = None,
) -> dict[str, Any]:
    """Load JSONL spans and triage traces with tenant-isolation auditing (M4)."""
    raise NotImplementedError("M4 triage_file is not implemented in M1 baseline")


def main(argv: Sequence[str] | None = None) -> int:
    raise NotImplementedError("M4 trace_triage CLI is not implemented in M1 baseline")


if __name__ == "__main__":
    raise SystemExit(main())
