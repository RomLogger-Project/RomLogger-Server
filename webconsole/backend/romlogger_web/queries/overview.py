"""Bounded-cost dashboard overview."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes)
from .catalog import parameter_catalog
from .logs import runs


# -------------------------------------------------------------------- overview

LATEST_OTHER_CLASS_DAYS = 7
OVERVIEW_RECENT_RUNS = 5


def overview(conn, vid: UUID, tz: str) -> dict:
    """Bounded-cost overview: no query scans the whole vehicle history.

    - latest per sensor and data class: from the per-segment summary, then the records of that
      one moment. (Searching the records for a class that has none read days of them.) The older
      class is shown only within LATEST_OTHER_CLASS_DAYS of the newer one.
    - counts: over the OVERVIEW_RECENT_RUNS most recently created runs (labelled);
      totals are the run count and PostgreSQL row estimates.
    """
    latest = []
    newest: dict = {}       # sensor -> class -> newest capture time
    for r in conn.execute(
            """SELECT sensor_kind AS sensor, source_kind = 'synthetic' AS synthetic, max(last_at) AS last
               FROM v1_segment_summary WHERE vehicle_id=%s GROUP BY 1, 2""", (vid,)):
        newest.setdefault(r["sensor"], {})[SYNTH if r["synthetic"] else REAL] = r["last"]
    for sensor in ("ecu", "gnss", "imu"):
        found = newest.get(sensor, {})
        for cls in (REAL, SYNTH):
            if cls not in found or found[cls] < max(found.values()) - timedelta(days=LATEST_OTHER_CLASS_DAYS):
                continue
            received = conn.execute(
                f"""SELECT max(r.received_at) AS at FROM v1_records r
                    WHERE r.vehicle_id=%(v)s AND r.captured_at=%(t)s AND r.kind='observation'
                      AND COALESCE(r.sensor_kind,'ecu')=%(s)s AND {_cls(cls)}""",
                {"v": vid, "t": found[cls], "s": sensor}).fetchone()["at"]
            latest.append({"sensor_kind": sensor, "data": cls,
                           "last_captured_at": _iso(found[cls]), "last_received_at": _iso(received)})
    total_runs = conn.execute("SELECT count(*) AS n FROM v1_runs WHERE vehicle_id=%s", (vid,)).fetchone()["n"]
    recent = runs(conn, vid, None, None, "all", tz, OVERVIEW_RECENT_RUNS, 0)["items"]
    est = conn.execute(
        """SELECT c.relname, GREATEST(c.reltuples, 0)::bigint AS est FROM pg_class c
           JOIN pg_namespace n ON n.oid=c.relnamespace AND n.nspname='public'
           WHERE c.relname IN ('v1_records','v1_values')""").fetchall()
    return {
        "vehicle_id": str(vid),
        "latest": latest,
        "latest_other_class_window_days": LATEST_OTHER_CLASS_DAYS,
        "runs": total_runs,
        "counts_scope_runs": len(recent),
        "real_observations": sum(r["real_observations"] for r in recent),
        "synthetic_observations": sum(r["synthetic_observations"] for r in recent),
        "gap_records": sum(r["gap_records"] for r in recent),
        "event_records": sum(r["event_records"] for r in recent),
        "first_captured_at": None,
        "table_row_estimates": {r["relname"]: r["est"] for r in est},
        "parameters": parameter_catalog(conn, vid),
        "recent_runs": recent,
    }
