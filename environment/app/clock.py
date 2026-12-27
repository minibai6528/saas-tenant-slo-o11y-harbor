# SPDX-License-Identifier: MIT
"""Deterministic monotonic VirtualClock decoupled from wall-clock calls."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

DEFAULT_CLOCK_ISO = "2026-05-01T00:00:00+00:00"


def parse_iso_utc(raw: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class VirtualClock:
    """Monotonic simulated clock immune to wall-clock spoofing and backward rewinds."""

    def __init__(self, initial_iso: str | None = None) -> None:
        raw = initial_iso or os.environ.get("SAAS_CLOCK_ISO", DEFAULT_CLOCK_ISO)
        self._current: datetime = parse_iso_utc(raw)

    def now(self) -> datetime:
        return self._current

    def now_iso(self) -> str:
        return self._current.isoformat()

    def advance(self, seconds: float) -> datetime:
        if seconds < 0:
            raise ValueError(f"VirtualClock cannot move backward by {seconds} seconds")
        self._current = self._current + timedelta(seconds=float(seconds))
        return self._current

    def set(self, target: datetime | str) -> datetime:
        dt = parse_iso_utc(target) if isinstance(target, str) else target
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        else:
            dt = dt.astimezone(UTC)
        if dt < self._current:
            raise ValueError(
                f"VirtualClock rewind rejected: {dt.isoformat()} < {self._current.isoformat()}"
            )
        self._current = dt
        return self._current
