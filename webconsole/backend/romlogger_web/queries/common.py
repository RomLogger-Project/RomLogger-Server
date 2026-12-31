"""Shared helpers of the read queries (fixed SQL, parameter binding only).

Conventions
- ``data`` is ``"real"`` (source_kind <> 'synthetic') or ``"synthetic"``; real and
  synthetic observations are never merged into one series/statistic.
- Time windows are half-open ``[lo, hi)`` in UTC and are always bounded by the caller.
- Missing values are never filled: a record without a value has no point, and
  breaks are emitted as ``None`` so charts do not draw lines across gaps.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID

from ..config import Settings  # noqa: F401

REAL, SYNTH = "real", "synthetic"
POSITION_IDS = ("gnss.latitude", "gnss.longitude")


def _cls(data: str) -> str:
    # SQL fragment chosen from a fixed set (never caller text).
    if data == REAL:
        return "r.source_kind <> 'synthetic'"
    if data == SYNTH:
        return "r.source_kind = 'synthetic'"
    return "TRUE"


# The values of record ``r``, to be joined to v1_records. They come from the received record itself,
# not from v1_values: its rows are spread over the whole table, so reading one drive meant reading
# most of it (tens of seconds when not in memory). The records of a drive lie next to each other.
# Ingest writes both from the same list.
RECORD_VALUES = "LATERAL jsonb_to_recordset(r.payload->'values') AS v(parameter_id text, value float8)"


@contextmanager
def read_scattered(conn):
    """For a query whose rows lie on many separate pages (gap/event records, GNSS fixes): a plain
    index scan waits for the pages one at a time (seconds when they are not in memory); a bitmap
    scan asks for many at once (effective_io_concurrency, set by Database.read)."""
    conn.execute("SELECT set_config('enable_indexscan', 'off', true)")
    yield
    # Not in a finally: after an error the transaction is over, and the setting with it.
    conn.execute("SELECT set_config('enable_indexscan', 'on', true)")


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)




# gap/event class. 'ecu'/'synthetic' markers carry their class in source_kind. The
# Android agent sends every event/gap with source_kind='agent' (real or synthetic run
# alike), so an agent marker takes the class of its run's observations: only synthetic
# -> synthetic, only non-synthetic -> real, mixed or no observations -> unknown.
# 'unknown' is never presented as real or synthetic; it is kept in every filter so that
# a gap is not hidden, and is labelled explicitly (API/UI/CSV alike).
UNKNOWN = "unknown"


def _run_cls_ctes(agent_runs_sql: str) -> str:
    """CTEs ``arun`` (run_id, has_s, has_r) for the runs selected by agent_runs_sql.
    Each run is evaluated once, from the summary of its segments."""
    return f"""arun_ids AS MATERIALIZED ({agent_runs_sql}),
      arun AS MATERIALIZED (SELECT a.run_id,
        EXISTS (SELECT 1 FROM v1_segment_summary o WHERE o.run_id=a.run_id
                AND o.source_kind='synthetic') AS has_s,
        EXISTS (SELECT 1 FROM v1_segment_summary o WHERE o.run_id=a.run_id
                AND o.source_kind<>'synthetic') AS has_r
        FROM arun_ids a)"""


# needs ``LEFT JOIN arun ON arun.run_id = r.run_id``
MARKER_CLASS = """CASE WHEN r.source_kind='synthetic' THEN 'synthetic'
      WHEN r.source_kind<>'agent' THEN 'real'
      WHEN arun.has_s AND NOT arun.has_r THEN 'synthetic'
      WHEN arun.has_r AND NOT arun.has_s THEN 'real'
      ELSE 'unknown' END"""


def _marker_keep(data: str, expr: str = MARKER_CLASS) -> str:
    # fixed SQL fragments only
    if data == REAL:
        return f"({expr}) IN ('real','unknown')"
    if data == SYNTH:
        return f"({expr}) IN ('synthetic','unknown')"
    return "TRUE"
