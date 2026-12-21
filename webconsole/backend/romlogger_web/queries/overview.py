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

    - latest per sensor: newest observation via the (vehicle, sensor, captured_at)
      index; the other data class is searched only within LATEST_OTHER_CLASS_DAYS
      before that newest observation.
    - counts: over the OVERVIEW_RECENT_RUNS most recently created runs (labelled);
      totals are the run count and PostgreSQL row estimates.
    """
    latest = []
    for sensor in ("ecu", "gnss", "imu"):
        cond = "r.sensor_kind IS NULL" if sensor == "ecu" else "r.sensor_kind = %(s)s"
        base = f"""SELECT r.captured_at, r.received_at, r.source_kind FROM v1_records r
                   WHERE r.vehicle_id=%(v)s AND r.kind='observation' AND {cond}"""
        newest = conn.execute(base + " ORDER BY r.captured_at DESC LIMIT 1", {"v": vid, "s": sensor}).fetchone()
        if newest is None and sensor == "ecu":
            newest = conn.execute(base.replace("r.sensor_kind IS NULL", "r.sensor_kind = 'ecu'")
                                  + " ORDER BY r.captured_at DESC LIMIT 1", {"v": vid}).fetchone()
        if newest is None:
            continue
        found = {SYNTH if newest["source_kind"] == "synthetic" else REAL: newest}
        other = REAL if SYNTH in found else SYNTH
        hit = conn.execute(base + f" AND {_cls(other)} AND r.captured_at >= %(since)s"
                           " ORDER BY r.captured_at DESC LIMIT 1",
                           {"v": vid, "s": sensor,
                            "since": newest["captured_at"] - timedelta(days=LATEST_OTHER_CLASS_DAYS)}).fetchone()
        if hit:
            found[other] = hit
        for cls in (REAL, SYNTH):
            if cls in found:
                latest.append({"sensor_kind": sensor, "data": cls,
                               "last_captured_at": _iso(found[cls]["captured_at"]),
                               "last_received_at": _iso(found[cls]["received_at"])})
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
