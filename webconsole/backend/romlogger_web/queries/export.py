"""Long-format CSV export query."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes)


# ---------------------------------------------------------------------- export

_EXPORT_WINDOW = """r.vehicle_id=%(v)s
        AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
        AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
        AND (%(cut)s::timestamptz IS NULL OR r.received_at <= %(cut)s::timestamptz)"""


def export_query(data: str, select: str, order: str = "") -> str:
    """Long-format export query. ``cut`` (received_at upper bound, taken from the
    pre-count transaction) makes the pre-count and the streamed rows cover the same
    records even when late uploads arrive in between."""
    agent_runs = (f"SELECT DISTINCT r.run_id FROM v1_records r WHERE {_EXPORT_WINDOW} "
                  "AND %(markers)s AND r.kind IN ('gap','event') AND r.source_kind='agent'")
    return f"""WITH {_run_cls_ctes(agent_runs)}
      SELECT {select}
      FROM v1_records r
      LEFT JOIN arun ON arun.run_id = r.run_id
      LEFT JOIN v1_values v ON v.record_id = r.record_id
        AND (cardinality(%(pids)s::text[]) = 0 OR v.parameter_id = ANY(%(pids)s::text[]))
        AND (%(pos)s OR v.parameter_id <> ALL(%(posids)s::text[]))
      WHERE {_EXPORT_WINDOW}
        AND ((r.kind='observation' AND {_cls(data)} AND v.parameter_id IS NOT NULL)
             OR (%(markers)s AND r.kind IN ('gap','event') AND {_marker_keep(data)}))
      {order}"""


EXPORT_COLUMNS = f"""r.record_id, r.run_id, r.segment_id, r.kind, r.captured_at, r.received_at,
  r.source_kind, CASE WHEN r.kind='observation' THEN COALESCE(r.sensor_kind,'ecu') END AS sensor_kind,
  r.profile_revision_id, r.sequence, v.parameter_id, v.value,
  CASE WHEN r.kind <> 'observation' THEN left(r.payload->>'event_type', 120) END AS event_type,
  CASE WHEN r.kind = 'observation' THEN
    CASE WHEN r.source_kind='synthetic' THEN 'synthetic' ELSE 'real' END
  ELSE {MARKER_CLASS} END AS data_class"""
