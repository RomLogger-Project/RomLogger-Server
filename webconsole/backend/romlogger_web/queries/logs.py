"""Log calendar, runs, run detail and gap/event markers."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes, read_scattered)
from .catalog import parameter_catalog, profiles


# -------------------------------------------------------------------- calendar

# The gap/event records of the range, read once.
_CAL_MARKS = """marks AS MATERIALIZED (
        SELECT r.captured_at, r.run_id, r.kind, r.source_kind FROM v1_records r
        WHERE r.vehicle_id=%(v)s AND r.kind IN ('gap','event')
          AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s)"""
_CAL_AGENT_RUNS = "SELECT DISTINCT run_id FROM marks WHERE kind='gap' AND source_kind='agent'"

# A segment within one local day is counted from its summary. Records are counted only for a
# segment that crosses midnight or an end of the range, from the index v1_records_run_time alone.
# (All observations of a segment have the sensor kind of its profile, so it needs no check.)
_CAL_ROWS = f"""segs AS MATERIALIZED (
        SELECT s.*, (s.first_at AT TIME ZONE %(tz)s)::date AS day,
               s.first_at >= %(lo)s AND s.last_at < %(hi)s
                 AND (s.first_at AT TIME ZONE %(tz)s)::date = (s.last_at AT TIME ZONE %(tz)s)::date AS whole
        FROM v1_segment_summary s
        WHERE s.vehicle_id=%(v)s AND s.first_at < %(hi)s AND s.last_at >= %(lo)s),
      rows AS (
        SELECT day, run_id, 'observation' AS kind, source_kind, sensor_kind, n, NULL AS cls FROM segs WHERE whole
        UNION ALL
        SELECT x.day, s.run_id, 'observation', s.source_kind, s.sensor_kind, x.n, NULL
        FROM segs s CROSS JOIN LATERAL (
          SELECT (r.captured_at AT TIME ZONE %(tz)s)::date AS day, count(*) AS n FROM v1_records r
          WHERE r.run_id=s.run_id AND r.vehicle_id=%(v)s AND r.segment_id=s.segment_id
            AND r.kind='observation' AND r.source_kind=s.source_kind
            AND r.captured_at >= greatest(s.first_at, %(lo)s) AND r.captured_at <= s.last_at
            AND r.captured_at < %(hi)s
          GROUP BY 1) x WHERE NOT s.whole
        UNION ALL
        SELECT (r.captured_at AT TIME ZONE %(tz)s)::date, r.run_id, r.kind, r.source_kind, NULL, 1, {MARKER_CLASS}
        FROM marks r LEFT JOIN arun ON arun.run_id = r.run_id)"""


def calendar(conn, vid: UUID, tz: str, lo: datetime, hi: datetime) -> list[dict]:
    with read_scattered(conn):
        rows = conn.execute(
            f"""WITH {_CAL_MARKS}, {_run_cls_ctes(_CAL_AGENT_RUNS)}, {_CAL_ROWS}
               SELECT day,
                      COALESCE(sum(n) FILTER (WHERE kind='observation' AND source_kind<>'synthetic'), 0)::bigint AS real_obs,
                      COALESCE(sum(n) FILTER (WHERE kind='observation' AND source_kind='synthetic'), 0)::bigint AS synth_obs,
                      count(*) FILTER (WHERE kind='gap') AS gaps,
                      count(*) FILTER (WHERE kind='gap' AND cls='synthetic') AS synth_gaps,
                      count(*) FILTER (WHERE kind='gap' AND cls='unknown') AS unknown_gaps,
                      count(DISTINCT run_id) AS runs,
                      array_agg(DISTINCT sensor_kind) FILTER (WHERE kind='observation') AS sensors,
                      bool_or(kind='observation' AND sensor_kind='gnss') AS has_gnss
               FROM rows GROUP BY day ORDER BY day""", {"tz": tz, "v": vid, "lo": lo, "hi": hi}).fetchall()
    out = []
    for r in rows:
        if r["real_obs"] and r["synth_obs"]:
            cls = "mixed"
        elif r["real_obs"]:
            cls = "real_only"
        elif r["synth_obs"]:
            cls = "synthetic_only"
        else:
            cls = "no_observations"   # only gap/event records that day
        out.append({"date": r["day"].isoformat(), "runs": r["runs"],
                    "real_observations": r["real_obs"], "synthetic_observations": r["synth_obs"],
                    "gap_records": r["gaps"], "synthetic_gap_records": r["synth_gaps"],
                    "unknown_class_gap_records": r["unknown_gaps"],
                    "sensor_kinds": sorted(r["sensors"] or []),
                    "has_gnss": bool(r["has_gnss"]), "data_class": cls})
    return out


# ------------------------------------------------------------------------ runs

# Observations are counted in v1_segment_summary, which ingest keeps up to date: the records
# themselves (hundreds of thousands per hour) are not read. gap/event records are few and
# have their own index. A run with only gap/event records falls back to _RUN_AGG_MARKERS_ONLY.
_RUN_AGG_OBS = """
  SELECT run_id, min(first_at) AS ofirst, max(last_at) AS olast,
    COALESCE(sum(n) FILTER (WHERE source_kind<>'synthetic'), 0)::bigint AS real_obs,
    COALESCE(sum(n) FILTER (WHERE source_kind='synthetic'), 0)::bigint AS synth_obs,
    COALESCE(sum(n) FILTER (WHERE sensor_kind='ecu'), 0)::bigint AS ecu_obs,
    COALESCE(sum(n) FILTER (WHERE sensor_kind='gnss'), 0)::bigint AS gnss_obs,
    COALESCE(sum(n) FILTER (WHERE sensor_kind='imu'), 0)::bigint AS imu_obs,
    min(first_received) AS first_received, max(last_received) AS last_received,
    array_agg(DISTINCT source_kind) AS sources
  FROM v1_segment_summary WHERE run_id = ANY(%(ids)s::uuid[]) AND vehicle_id=%(v)s
  GROUP BY run_id"""

# Markers up to one day before/after the observations of their run belong to its span. The spans
# of neighbouring runs overlap, so each stretch of time is read once and then split by run.
_RUN_AGG_MARKERS = """
  WITH m AS MATERIALIZED (
    SELECT r.run_id, r.kind, r.captured_at, r.source_kind
    FROM unnest(%(from)s::timestamptz[], %(to)s::timestamptz[]) AS w(lo, hi)
    JOIN v1_records r ON r.captured_at >= w.lo AND r.captured_at <= w.hi
    WHERE r.vehicle_id=%(v)s AND r.kind IN ('gap','event'))
  SELECT m.run_id, count(*) FILTER (WHERE m.kind='gap') AS gaps,
    count(*) FILTER (WHERE m.kind='event') AS events,
    min(m.captured_at) AS mfirst, max(m.captured_at) AS mlast,
    array_agg(DISTINCT m.source_kind) AS msources
  FROM m
  JOIN unnest(%(ids)s::uuid[], %(los)s::timestamptz[], %(his)s::timestamptz[]) AS o(run_id, lo, hi)
    ON o.run_id = m.run_id AND m.captured_at >= o.lo AND m.captured_at <= o.hi
  GROUP BY m.run_id"""


def _merged(spans: list) -> list:
    """The same stretches of time without overlaps, in order."""
    out: list = []
    for lo, hi in sorted(spans):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def _run_markers(conn, vid: UUID, ids: list, los: list, his: list) -> dict:
    windows = _merged(list(zip(los, his)))
    with read_scattered(conn):
        return {m["run_id"]: m for m in conn.execute(_RUN_AGG_MARKERS, {
            "v": vid, "ids": ids, "los": los, "his": his,
            "from": [w[0] for w in windows], "to": [w[1] for w in windows]}).fetchall()}


_RUN_AGG_MARKERS_ONLY = """
  SELECT r.run_id, min(r.captured_at) AS first, max(r.captured_at) AS last,
    0 AS real_obs, 0 AS synth_obs, 0 AS ecu_obs, 0 AS gnss_obs, 0 AS imu_obs,
    count(*) FILTER (WHERE r.kind='gap') AS gaps, count(*) FILTER (WHERE r.kind='event') AS events,
    min(r.received_at) AS first_received, max(r.received_at) AS last_received,
    array_agg(DISTINCT r.source_kind) AS sources, NULL::text[] AS msources
  FROM v1_records r WHERE r.vehicle_id=%(v)s AND r.run_id = ANY(%(ids)s::uuid[])
    AND r.kind IN ('gap','event')
    AND (%(lo)s::timestamptz IS NULL OR r.captured_at >= %(lo)s::timestamptz - interval '1 day')
    AND (%(hi)s::timestamptz IS NULL OR r.captured_at < %(hi)s::timestamptz + interval '1 day')
  GROUP BY r.run_id"""


def run_aggregates(conn, vid: UUID, ids: list, lo=None, hi=None) -> list[dict]:
    rows = conn.execute(_RUN_AGG_OBS, {"v": vid, "ids": ids}).fetchall()
    if rows:
        day = timedelta(days=1)
        los, his = [r["ofirst"] - day for r in rows], [r["olast"] + day for r in rows]
        marks = _run_markers(conn, vid, [r["run_id"] for r in rows], los, his)
        for r in rows:
            m = marks.get(r["run_id"])
            r.update(gaps=m["gaps"] if m else 0, events=m["events"] if m else 0,
                     msources=m["msources"] if m else None,
                     first=min(r["ofirst"], m["mfirst"]) if m else r["ofirst"],
                     last=max(r["olast"], m["mlast"]) if m else r["olast"])
    missing = [i for i in ids if i not in {r["run_id"] for r in rows}]
    if missing:
        with read_scattered(conn):
            rows += conn.execute(_RUN_AGG_MARKERS_ONLY, {"v": vid, "ids": missing, "lo": lo, "hi": hi}).fetchall()
    for r in rows:
        r["sources"] = sorted(set(r["sources"] or []) | set(r.get("msources") or []))
    return rows


def _run_item(a: dict, device_id, tz) -> dict:
    from zoneinfo import ZoneInfo
    z = ZoneInfo(tz)
    first_local, last_local = a["first"].astimezone(z), a["last"].astimezone(z)
    if a["real_obs"] and a["synth_obs"]:
        cls = "mixed"
    elif a["real_obs"]:
        cls = "real_only"
    elif a["synth_obs"]:
        cls = "synthetic_only"
    else:
        cls = "no_observations"
    return {
        "run_id": str(a["run_id"]), "device_id": str(device_id),
        "first_captured_at": _iso(a["first"]), "last_captured_at": _iso(a["last"]),
        "first_received_at": _iso(a["first_received"]), "last_received_at": _iso(a["last_received"]),
        "duration_s": round((a["last"] - a["first"]).total_seconds(), 3),
        "local_start_date": first_local.date().isoformat(),
        "local_end_date": last_local.date().isoformat(),
        "spans_midnight": first_local.date() != last_local.date(),
        "real_observations": a["real_obs"], "synthetic_observations": a["synth_obs"],
        "ecu_observations": a["ecu_obs"], "gnss_observations": a["gnss_obs"],
        "imu_observations": a["imu_obs"], "gap_records": a["gaps"], "event_records": a["events"],
        "source_kinds": sorted(a["sources"] or []), "data_class": cls, "overlaps_with": [], "real_overlaps_with": [],
    }


def _runs_in(conn, vid: UUID, lo: datetime, hi: datetime) -> list:
    """Runs with at least one record in [lo, hi). Records are looked up only for a segment
    that starts before and ends after the range: it may have no record inside."""
    args = {"v": vid, "lo": lo, "hi": hi}
    ids = {r["run_id"] for r in conn.execute(
        """SELECT run_id FROM v1_segment_summary s WHERE s.vehicle_id=%(v)s
             AND s.first_at < %(hi)s AND s.last_at >= %(lo)s
             AND (s.first_at >= %(lo)s OR s.last_at < %(hi)s OR EXISTS (
               SELECT 1 FROM v1_records r WHERE r.vehicle_id=%(v)s AND r.segment_id=s.segment_id
                 AND r.run_id=s.run_id AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
                 AND r.kind='observation'))""", args)}
    with read_scattered(conn):
        ids |= {r["run_id"] for r in conn.execute(
            """SELECT DISTINCT r.run_id FROM v1_records r WHERE r.vehicle_id=%(v)s AND r.kind IN ('gap','event')
                 AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s""", args)}
    return list(ids)


def runs(conn, vid: UUID, lo: datetime | None, hi: datetime | None, data: str, tz: str,
         limit: int, offset: int) -> dict:
    """Runs having any record in [lo, hi) (or all runs), each with its FULL span."""
    if lo is None or hi is None:
        # No window: the most recently created runs (v1_runs is small; never scan records).
        ids = [r["run_id"] for r in conn.execute(
            """SELECT run_id FROM v1_runs WHERE vehicle_id=%s
               ORDER BY created_at DESC, run_id DESC LIMIT %s""", (vid, min(200, limit + offset)))]
    else:
        ids = _runs_in(conn, vid, lo, hi)
    if not ids:
        return {"items": [], "total": 0}
    devs = {r["run_id"]: r["device_id"] for r in conn.execute(
        "SELECT run_id, device_id FROM v1_runs WHERE run_id = ANY(%s::uuid[])", (ids,))}
    items = [_run_item(a, devs.get(a["run_id"]), tz)
             for a in run_aggregates(conn, vid, ids, lo, hi)]
    # Overlap among the runs found (same vehicle, intersecting capture spans).
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            if a["first_captured_at"] <= b["last_captured_at"] and b["first_captured_at"] <= a["last_captured_at"]:
                for x, y in ((a, b), (b, a)):
                    x["overlaps_with"].append(y["run_id"])
                    if y["data_class"] != "synthetic_only":
                        x["real_overlaps_with"].append(y["run_id"])
    if data == REAL:
        items = [x for x in items if x["data_class"] != "synthetic_only"]
    elif data == SYNTH:
        items = [x for x in items if x["synthetic_observations"]]
    items.sort(key=lambda x: (x["first_captured_at"], x["run_id"]), reverse=True)
    return {"items": items[offset:offset + limit], "total": len(items)}


def run_detail(conn, vid: UUID, run_id: UUID, tz: str) -> dict | None:
    dev = conn.execute("SELECT device_id FROM v1_runs WHERE run_id=%s AND vehicle_id=%s",
                       (run_id, vid)).fetchone()
    if not dev:
        return None
    aggs = run_aggregates(conn, vid, [run_id])
    agg = aggs[0] if aggs else None
    if agg is None:
        return {"run_id": str(run_id), "device_id": str(dev["device_id"]), "empty": True,
                "segments": [], "markers": [], "parameters": []}
    item = _run_item(agg, dev["device_id"], tz)
    # Same overlap rule as the run list: other runs with records inside this run's span.
    others = runs(conn, vid, agg["first"], agg["last"] + timedelta(microseconds=1), "all", tz, 200, 0)
    same = next((x for x in others["items"] if x["run_id"] == str(run_id)), None)
    if same:
        item["overlaps_with"], item["real_overlaps_with"] = same["overlaps_with"], same["real_overlaps_with"]
    profs = profiles(conn, vid)
    segs = conn.execute(
        """SELECT s.segment_id, s.profile_revision_id, min(x.first_at) AS first,
                  max(x.last_at) AS last, COALESCE(sum(x.n), 0)::bigint AS n
           FROM v1_segments s LEFT JOIN v1_segment_summary x
             ON x.segment_id = s.segment_id AND x.vehicle_id=%s
           WHERE s.run_id=%s GROUP BY s.segment_id, s.profile_revision_id ORDER BY first NULLS LAST""",
        (vid, run_id)).fetchall()
    item["segments"] = [{
        "segment_id": str(s["segment_id"]),
        "profile_revision_id": None if s["profile_revision_id"] is None else str(s["profile_revision_id"]),
        "sensor_kind": (profs.get(s["profile_revision_id"]) or {}).get("sensor_kind"),
        "first_captured_at": _iso(s["first"]), "last_captured_at": _iso(s["last"]),
        "observations": s["n"]} for s in segs]
    # Within its span: without one, the gap/event records of every earlier run were read too.
    item["markers"] = markers(conn, vid, run_id=run_id, lo=agg["first"],
                              hi=agg["last"] + timedelta(microseconds=1), limit=500)
    item["parameters"] = parameter_catalog(conn, vid, run_id)
    item["empty"] = False
    return item


def markers(conn, vid: UUID, run_id: UUID | None = None, lo=None, hi=None, limit=500,
            data: str = "all") -> list[dict]:
    """gap / event records (event_type only; event data is not exposed)."""
    where = """r.vehicle_id=%(v)s AND r.kind IN ('gap','event')
             AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
             AND (%(lo)s::timestamptz IS NULL OR r.captured_at >= %(lo)s::timestamptz)
             AND (%(hi)s::timestamptz IS NULL OR r.captured_at < %(hi)s::timestamptz)"""
    with read_scattered(conn):
        rows = conn.execute(
            f"""WITH {_run_cls_ctes(f"SELECT DISTINCT r.run_id FROM v1_records r WHERE {where} AND r.source_kind='agent'")}
               SELECT r.record_id, r.kind, r.captured_at, r.run_id, r.source_kind,
                      left(r.payload->>'event_type', 120) AS event_type, {MARKER_CLASS} AS cls
               FROM v1_records r LEFT JOIN arun ON arun.run_id = r.run_id
               WHERE {where} AND {_marker_keep(data)}
               ORDER BY r.captured_at, r.record_id LIMIT %(lim)s""",
            {"v": vid, "run": run_id, "lo": lo, "hi": hi, "lim": limit}).fetchall()
    return [{"record_id": str(r["record_id"]), "kind": r["kind"], "captured_at": _iso(r["captured_at"]),
             "t": _ms(r["captured_at"]), "run_id": str(r["run_id"]),
             "data": r["cls"], "source_kind": r["source_kind"],
             "event_type": r["event_type"]} for r in rows]


def run_span(conn, vid: UUID, run_id: UUID) -> tuple[datetime, datetime] | None:
    aggs = run_aggregates(conn, vid, [run_id])
    if not aggs or aggs[0]["first"] is None:
        return None
    return aggs[0]["first"], aggs[0]["last"]
