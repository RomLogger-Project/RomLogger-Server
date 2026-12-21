"""All read SQL of the Web Console (fixed SQL, parameter binding only).

Conventions
- ``data`` is ``"real"`` (source_kind <> 'synthetic') or ``"synthetic"``; real and
  synthetic observations are never merged into one series/statistic.
- Time windows are half-open ``[lo, hi)`` in UTC and are always bounded by the caller.
- Missing values are never filled: a record without a value has no point, and
  breaks are emitted as ``None`` so charts do not draw lines across gaps.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from uuid import UUID

from .config import Settings

REAL, SYNTH = "real", "synthetic"
POSITION_IDS = ("gnss.latitude", "gnss.longitude")


def _cls(data: str) -> str:
    # SQL fragment chosen from a fixed set (never caller text).
    if data == REAL:
        return "r.source_kind <> 'synthetic'"
    if data == SYNTH:
        return "r.source_kind = 'synthetic'"
    return "TRUE"


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


# --------------------------------------------------------------------- catalog

def profiles(conn, vid: UUID) -> dict:
    """profile_revision_id -> {sensor_kind, created_at, params{pid: (name, unit)}}."""
    out = {}
    for row in conn.execute(
            """SELECT profile_revision_id, created_at, payload FROM v1_profile_revisions
               WHERE vehicle_id=%s ORDER BY created_at, profile_revision_id""", (vid,)):
        payload = row["payload"] if isinstance(row["payload"], dict) else {}
        params = {}
        for p in payload.get("parameters") or []:
            if isinstance(p, dict) and isinstance(p.get("parameter_id"), str):
                params[p["parameter_id"]] = (p.get("name"), p.get("unit"))
        out[row["profile_revision_id"]] = {
            "sensor_kind": payload.get("sensor_kind") or "ecu",
            "created_at": row["created_at"], "params": params}
    return out


def vehicle_exists(conn, vid: UUID) -> bool:
    return conn.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s", (vid,)).fetchone() is not None


def run_vehicle(conn, run_id: UUID) -> UUID | None:
    row = conn.execute("SELECT vehicle_id FROM v1_runs WHERE run_id=%s", (run_id,)).fetchone()
    return row["vehicle_id"] if row else None


def list_vehicles(conn) -> list[dict]:
    vehicles = conn.execute(
        "SELECT vehicle_id, display_name, created_at FROM v1_vehicles ORDER BY display_name, vehicle_id"
    ).fetchall()
    devices = conn.execute(
        """SELECT d.device_id, d.vehicle_id, d.revoked_at, d.created_at,
                  s.reported_at, s.received_at AS status_received_at,
                  s.state->>'logger_state' AS logger_state,
                  s.state->>'agent_version' AS agent_version
           FROM v1_devices d LEFT JOIN v1_device_status s ON s.device_id = d.device_id
           ORDER BY d.created_at, d.device_id""").fetchall()
    out = []
    for v in vehicles:
        out.append({
            "vehicle_id": str(v["vehicle_id"]), "display_name": v["display_name"],
            "created_at": _iso(v["created_at"]),
            "devices": [{
                "device_id": str(d["device_id"]), "created_at": _iso(d["created_at"]),
                "revoked": d["revoked_at"] is not None, "revoked_at": _iso(d["revoked_at"]),
                "status_reported_at": _iso(d["reported_at"]),
                "status_received_at": _iso(d["status_received_at"]),
                "logger_state": d["logger_state"], "agent_version": d["agent_version"],
            } for d in devices if d["vehicle_id"] == v["vehicle_id"]],
        })
    return out


def parameter_catalog(conn, vid: UUID, run_id: UUID | None = None) -> list[dict]:
    """Parameters declared by the vehicle's profile revisions (optionally: used in a run).

    Name/unit of the latest profile revision win; all units seen are listed so a
    unit change is visible. Capability availability comes from the latest snapshot.
    """
    profs = profiles(conn, vid)
    if run_id is not None:
        used = {r["profile_revision_id"] for r in conn.execute(
            "SELECT DISTINCT profile_revision_id FROM v1_segments WHERE run_id=%s "
            "AND profile_revision_id IS NOT NULL", (run_id,))}
        profs = {k: p for k, p in profs.items() if k in used}
    caps = {}
    snap = conn.execute(
        """SELECT snapshot_id, observed_at FROM v1_capability_snapshots WHERE vehicle_id=%s
           ORDER BY observed_at DESC, snapshot_id DESC LIMIT 1""", (vid,)).fetchone()
    if snap:
        for row in conn.execute(
                "SELECT parameter_id, availability FROM v1_capability_parameters WHERE snapshot_id=%s",
                (snap["snapshot_id"],)):
            caps[row["parameter_id"]] = row["availability"]
    acc: dict[str, dict] = {}
    for prid, p in sorted(profs.items(), key=lambda kv: (kv[1]["created_at"], str(kv[0]))):
        for pid, (name, unit) in p["params"].items():
            a = acc.setdefault(pid, {"parameter_id": pid, "units_seen": [], "profile_revision_ids": []})
            a.update(name=name, unit=unit, sensor_kind=p["sensor_kind"])
            if unit not in a["units_seen"]:
                a["units_seen"].append(unit)
            a["profile_revision_ids"].append(str(prid))
    out = []
    for pid in sorted(acc, key=lambda x: (acc[x]["sensor_kind"], x)):
        a = acc[pid]
        a["unit_conflict"] = len(a["units_seen"]) > 1
        a["capability"] = caps.get(pid)
        a["is_position"] = pid in POSITION_IDS
        out.append(a)
    return out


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


# -------------------------------------------------------------------- calendar

_CAL_AGENT_RUNS = """SELECT DISTINCT r.run_id FROM v1_records r WHERE r.vehicle_id=%(v)s
      AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
      AND r.kind='gap' AND r.source_kind='agent'"""


def calendar(conn, vid: UUID, tz: str, lo: datetime, hi: datetime) -> list[dict]:
    rows = conn.execute(
        f"""WITH {_run_cls_ctes(_CAL_AGENT_RUNS)}
           SELECT (r.captured_at AT TIME ZONE %(tz)s)::date AS day,
                  count(*) FILTER (WHERE r.kind='observation' AND r.source_kind<>'synthetic') AS real_obs,
                  count(*) FILTER (WHERE r.kind='observation' AND r.source_kind='synthetic') AS synth_obs,
                  count(*) FILTER (WHERE r.kind='gap') AS gaps,
                  count(*) FILTER (WHERE r.kind='gap' AND ({MARKER_CLASS})='synthetic') AS synth_gaps,
                  count(*) FILTER (WHERE r.kind='gap' AND ({MARKER_CLASS})='unknown') AS unknown_gaps,
                  count(DISTINCT r.run_id) AS runs,
                  array_agg(DISTINCT COALESCE(r.sensor_kind,'ecu'))
                    FILTER (WHERE r.kind='observation') AS sensors,
                  bool_or(r.kind='observation' AND COALESCE(r.sensor_kind,'')='gnss') AS has_gnss
           FROM v1_records r LEFT JOIN arun ON arun.run_id = r.run_id
           WHERE r.vehicle_id=%(v)s AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
           GROUP BY 1 ORDER BY 1""", {"tz": tz, "v": vid, "lo": lo, "hi": hi}).fetchall()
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

# Observations use the partial unique index (run_id, sequence) WHERE kind='observation';
# gap/event records are looked up by time near the run (vehicle_time index), so no
# query scans the whole vehicle history. A run with only gap/event records falls back
# to _RUN_AGG_MARKERS_ONLY.
_RUN_AGG = """
  WITH o AS (
    SELECT r.run_id, min(r.captured_at) AS ofirst, max(r.captured_at) AS olast,
      count(*) FILTER (WHERE r.source_kind<>'synthetic') AS real_obs,
      count(*) FILTER (WHERE r.source_kind='synthetic') AS synth_obs,
      count(*) FILTER (WHERE COALESCE(r.sensor_kind,'ecu')='ecu') AS ecu_obs,
      count(*) FILTER (WHERE r.sensor_kind='gnss') AS gnss_obs,
      count(*) FILTER (WHERE r.sensor_kind='imu') AS imu_obs,
      min(r.received_at) AS first_received, max(r.received_at) AS last_received,
      array_agg(DISTINCT r.source_kind) AS sources
    FROM v1_records r
    WHERE r.kind='observation' AND r.run_id = ANY(%(ids)s::uuid[]) AND r.vehicle_id=%(v)s
    GROUP BY r.run_id)
  SELECT o.*, m.gaps, m.events, m.msources,
    LEAST(o.ofirst, m.mfirst) AS first, GREATEST(o.olast, m.mlast) AS last
  FROM o CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE r.kind='gap') AS gaps, count(*) FILTER (WHERE r.kind='event') AS events,
      min(r.captured_at) AS mfirst, max(r.captured_at) AS mlast,
      array_agg(DISTINCT r.source_kind) FILTER (WHERE r.source_kind IS NOT NULL) AS msources
    FROM v1_records r
    WHERE r.vehicle_id=%(v)s AND r.run_id=o.run_id AND r.kind IN ('gap','event')
      AND r.captured_at >= o.ofirst - interval '1 day' AND r.captured_at <= o.olast + interval '1 day') m"""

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
    rows = conn.execute(_RUN_AGG, {"v": vid, "ids": ids}).fetchall()
    missing = [i for i in ids if i not in {r["run_id"] for r in rows}]
    if missing:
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
        "source_kinds": sorted(a["sources"] or []), "data_class": cls, "overlaps_with": [],
    }


def runs(conn, vid: UUID, lo: datetime | None, hi: datetime | None, data: str, tz: str,
         limit: int, offset: int) -> dict:
    """Runs having any record in [lo, hi) (or all runs), each with its FULL span."""
    if lo is None or hi is None:
        # No window: the most recently created runs (v1_runs is small; never scan records).
        ids = [r["run_id"] for r in conn.execute(
            """SELECT run_id FROM v1_runs WHERE vehicle_id=%s
               ORDER BY created_at DESC, run_id DESC LIMIT %s""", (vid, min(200, limit + offset)))]
    else:
        ids = [r["run_id"] for r in conn.execute(
            """SELECT DISTINCT r.run_id FROM v1_records r WHERE r.vehicle_id=%(v)s
                 AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s""",
            {"v": vid, "lo": lo, "hi": hi})]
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
                a["overlaps_with"].append(b["run_id"])
                b["overlaps_with"].append(a["run_id"])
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
    item["overlaps_with"] = next((x["overlaps_with"] for x in others["items"]
                                  if x["run_id"] == str(run_id)), [])
    profs = profiles(conn, vid)
    segs = conn.execute(
        """SELECT s.segment_id, s.profile_revision_id, min(r.captured_at) AS first,
                  max(r.captured_at) AS last, count(r.record_id) AS n
           FROM v1_segments s LEFT JOIN v1_records r
             ON r.segment_id = s.segment_id AND r.vehicle_id=%s AND r.kind='observation'
           WHERE s.run_id=%s GROUP BY s.segment_id, s.profile_revision_id ORDER BY first NULLS LAST""",
        (vid, run_id)).fetchall()
    item["segments"] = [{
        "segment_id": str(s["segment_id"]),
        "profile_revision_id": None if s["profile_revision_id"] is None else str(s["profile_revision_id"]),
        "sensor_kind": (profs.get(s["profile_revision_id"]) or {}).get("sensor_kind"),
        "first_captured_at": _iso(s["first"]), "last_captured_at": _iso(s["last"]),
        "observations": s["n"]} for s in segs]
    item["markers"] = markers(conn, vid, run_id=run_id, limit=500)
    item["parameters"] = parameter_catalog(conn, vid, run_id)
    item["empty"] = False
    return item


# gap/event class. 'ecu'/'synthetic' markers carry their class in source_kind. The
# Android agent sends every event/gap with source_kind='agent' (real or synthetic run
# alike), so an agent marker takes the class of its run's observations: only synthetic
# -> synthetic, only non-synthetic -> real, mixed or no observations -> unknown.
# 'unknown' is never presented as real or synthetic; it is kept in every filter so that
# a gap is not hidden, and is labelled explicitly (API/UI/CSV alike).
UNKNOWN = "unknown"


def _run_cls_ctes(agent_runs_sql: str) -> str:
    """CTEs ``arun`` (run_id, has_s, has_r) for the runs selected by agent_runs_sql.
    Each run is evaluated once, through the (run_id, sequence) observation index."""
    return f"""arun_ids AS MATERIALIZED ({agent_runs_sql}),
      arun AS MATERIALIZED (SELECT a.run_id,
        EXISTS (SELECT 1 FROM v1_records o WHERE o.run_id=a.run_id AND o.kind='observation'
                AND o.source_kind='synthetic') AS has_s,
        EXISTS (SELECT 1 FROM v1_records o WHERE o.run_id=a.run_id AND o.kind='observation'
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


def markers(conn, vid: UUID, run_id: UUID | None = None, lo=None, hi=None, limit=500,
            data: str = "all") -> list[dict]:
    """gap / event records (event_type only; event data is not exposed)."""
    where = """r.vehicle_id=%(v)s AND r.kind IN ('gap','event')
             AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
             AND (%(lo)s::timestamptz IS NULL OR r.captured_at >= %(lo)s::timestamptz)
             AND (%(hi)s::timestamptz IS NULL OR r.captured_at < %(hi)s::timestamptz)"""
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


# ---------------------------------------------------------------------- series

def _scope(data: str) -> str:
    return f"""r.vehicle_id=%(v)s AND r.kind='observation' AND {_cls(data)}
      AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
      AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
      AND r.profile_revision_id = ANY(%(prids)s::uuid[])"""


def series(conn, s: Settings, vid: UUID, pids: list[str], lo: datetime, hi: datetime,
           data: str, run_id: UUID | None, basis: str, max_points: int) -> dict:
    profs = profiles(conn, vid)
    if run_id is not None:
        used = {r["profile_revision_id"] for r in conn.execute(
            "SELECT DISTINCT profile_revision_id FROM v1_segments WHERE run_id=%s", (run_id,))}
        profs = {k: p for k, p in profs.items() if k in used}
    xcol = "r.received_at" if basis == "received" else "r.captured_at"
    # received_at is the upload batch time: time breaks would cut every batch, so on
    # that axis only run/segment changes break the line.
    brk = s.series_break_seconds if basis != "received" else 10 ** 9
    out, notes = [], []
    for pid in pids:
        groups: dict = {}
        for prid, p in profs.items():
            if pid in p["params"]:
                name, unit = p["params"][pid]
                g = groups.setdefault(unit, {"prids": [], "name": name, "sensor_kind": p["sensor_kind"]})
                g["prids"].append(prid)
                g["name"] = name
        if not groups:
            out.append({"parameter_id": pid, "name": None, "unit": None, "sensor_kind": None,
                        "data": data, "points": [], "raw_count": 0, "downsampled": False,
                        "stats": None, "missing_reason": "not_defined"})
            continue
        produced = []
        for unit, g in groups.items():
            params = {"v": vid, "lo": lo, "hi": hi, "run": run_id, "prids": g["prids"], "pid": pid}
            sc = _scope(data)
            st = conn.execute(
                f"""SELECT count(*) AS n, min(v.value) AS lo, max(v.value) AS hi, avg(v.value) AS mean,
                       min({xcol}) AS first, max({xcol}) AS last
                    FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=%(pid)s
                    WHERE {sc}""", params).fetchone()
            missing = conn.execute(
                f"""SELECT count(*) AS n FROM v1_records r WHERE {sc} AND NOT EXISTS (
                      SELECT 1 FROM v1_values v WHERE v.record_id=r.record_id AND v.parameter_id=%(pid)s)""",
                params).fetchone()["n"]
            item = {"parameter_id": pid, "name": g["name"], "unit": unit, "sensor_kind": g["sensor_kind"],
                    "data": data, "raw_count": st["n"], "downsampled": False, "points": [],
                    "stats": {"count": st["n"], "min": st["lo"], "max": st["hi"],
                              "mean": None if st["mean"] is None else float(st["mean"]),
                              "first": _iso(st["first"]), "last": _iso(st["last"]),
                              "missing_count": missing},
                    "missing_reason": None if st["n"] else "no_values_in_range"}
            if st["n"] and st["n"] <= max_points:
                rows = conn.execute(
                    f"""SELECT {xcol} AS t, v.value, r.run_id, r.segment_id
                        FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=%(pid)s
                        WHERE {sc} ORDER BY {xcol}, r.record_id""", params).fetchall()
                item["points"] = _with_breaks(rows, brk)
            elif st["n"]:
                nb = max(1, max_points // 2)
                e0, e1 = st["first"].timestamp(), st["last"].timestamp() + 0.001
                rows = conn.execute(
                    f"""WITH p AS (
                          SELECT extract(epoch FROM {xcol})::float8 AS e, v.value, r.segment_id AS seg
                          FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=%(pid)s
                          WHERE {sc})
                        SELECT width_bucket(e, %(e0)s, %(e1)s, %(nb)s) AS b, seg, count(*) AS n,
                          min(e) AS emin, max(e) AS emax, min(value) AS vlo, max(value) AS vhi,
                          (array_agg(e ORDER BY value ASC, e))[1] AS elo,
                          (array_agg(e ORDER BY value DESC, e))[1] AS ehi
                        FROM p GROUP BY 1, 2 ORDER BY min(e)""",
                    {**params, "e0": e0, "e1": e1, "nb": nb}).fetchall()
                item["points"] = _bucket_points(rows, brk)
                item["downsampled"] = True
            produced.append(item)
        # A unit group with no values in range is noise when another unit has data.
        with_data = [i for i in produced if i["raw_count"]]
        if with_data and len(with_data) < len(produced):
            produced = with_data
        if len(produced) > 1:
            notes.append(f"unit_conflict:{pid}")
        out.extend(produced)
    return {"series": out, "markers": markers(conn, vid, run_id=run_id, lo=lo, hi=hi, data=data),
            "window": {"from": _iso(lo), "to": _iso(hi)}, "time_basis": basis, "data": data,
            "notes": notes}


def _with_breaks(rows, break_s: int) -> list:
    pts, prev = [], None
    for r in rows:
        if prev is not None and (
                (r["t"] - prev["t"]).total_seconds() > break_s
                or r["run_id"] != prev["run_id"] or r["segment_id"] != prev["segment_id"]):
            pts.append(None)
        pts.append([_ms(r["t"]), r["value"]])
        prev = r
    return pts


def _bucket_points(rows, break_s: float) -> list:
    """Two samples (min, max) per (time bucket, segment); never join across a segment
    change or a real time gap longer than break_s between neighbouring buckets."""
    pts, prev = [], None
    for r in rows:
        if prev is not None and (r["seg"] != prev["seg"] or r["emin"] - prev["emax"] > break_s):
            pts.append(None)
        for e, val in sorted({(r["elo"], r["vlo"]), (r["ehi"], r["vhi"])}):
            pts.append([int(e * 1000), val])
        prev = r
    return pts


# ----------------------------------------------------------------------- trips

def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


STATIONARY_MPS = 0.5          # both fixes slower than this: step not counted as distance
STATIONARY_MIN_STEP_M = 3.0   # without speed: steps shorter than this are not counted


def build_track(points: list[dict], s: Settings) -> dict:
    """Split GNSS fixes into continuous segments and estimate distance.

    A new segment starts at a run/segment change, a time gap > gnss_break_seconds,
    a GNSS observation without a latitude/longitude pair (dropped; the track is not
    drawn across it), a fix with accuracy worse than gnss_max_accuracy_m (dropped), or an implied
    jump speed > gnss_max_speed_mps. Distance is summed only inside segments, and
    steps where both fixes report < STATIONARY_MPS (or, without speed, steps shorter
    than STATIONARY_MIN_STEP_M) are not counted, so standing-still jitter adds nothing.
    """
    segs, cur, prev = [], [], None
    dropped = 0
    for p in points:
        if (p["lat"] is None or p["lon"] is None
                or (p["acc"] is not None and p["acc"] > s.gnss_max_accuracy_m)):
            dropped += 1
            if cur:
                segs.append(cur)
            cur, prev = [], None
            continue
        if prev is not None:
            dt = (p["t"] - prev["t"]).total_seconds()
            d = haversine_m(prev["lat"], prev["lon"], p["lat"], p["lon"])
            if (p["run_id"] != prev["run_id"] or p["segment_id"] != prev["segment_id"]
                    or dt > s.gnss_break_seconds or dt <= 0 or d / dt > s.gnss_max_speed_mps):
                segs.append(cur)
                cur = []
                p = {**p, "_d": 0.0}
            elif (p["speed"] is not None and prev["speed"] is not None
                  and p["speed"] < STATIONARY_MPS and prev["speed"] < STATIONARY_MPS):
                p = {**p, "_d": 0.0}      # both fixes report standing still: GNSS jitter
            elif p["speed"] is None and d < STATIONARY_MIN_STEP_M:
                p = {**p, "_d": 0.0}      # no speed reported and below noise floor
            else:
                p = {**p, "_d": d}
        else:
            p = {**p, "_d": 0.0}
        cur.append(p)
        prev = p
    if cur:
        segs.append(cur)
    segs = [g for g in segs if g]
    distance = sum(q["_d"] for g in segs for q in g)
    speeds = [q["speed"] for g in segs for q in g if q["speed"] is not None]
    moving = sum((g[-1]["t"] - g[0]["t"]).total_seconds() for g in segs if len(g) > 1)
    total = sum(len(g) for g in segs)
    budget = max(2, s.trip_track_max_points)
    track = []
    for g in segs:
        share = max(2, int(budget * len(g) / max(1, total)))
        step = max(1, math.ceil(len(g) / share))
        sel = g[::step]
        if sel[-1] is not g[-1]:
            sel.append(g[-1])
        track.append([[round(q["lat"], 6), round(q["lon"], 6), _ms(q["t"]),
                       None if q["speed"] is None else round(q["speed"], 2)] for q in sel])
    return {
        "segments": track, "segment_count": len(segs), "fixes_used": total, "fixes_dropped": dropped,
        "distance_m": round(distance, 1), "covered_s": round(moving, 1),
        "speed_mps": None if not speeds else {
            "max": max(speeds), "mean": sum(speeds) / len(speeds), "count": len(speeds)},
        "start": None if not segs else {"lat": round(segs[0][0]["lat"], 6), "lon": round(segs[0][0]["lon"], 6),
                                        "t": _ms(segs[0][0]["t"])},
        "end": None if not segs else {"lat": round(segs[-1][-1]["lat"], 6),
                                      "lon": round(segs[-1][-1]["lon"], 6), "t": _ms(segs[-1][-1]["t"])},
    }


def gnss_points(conn, vid: UUID, lo: datetime, hi: datetime, data: str, run_id: UUID | None,
                limit: int) -> list[dict]:
    rows = conn.execute(
        f"""SELECT r.record_id, r.run_id, r.segment_id, r.captured_at AS t,
              max(v.value) FILTER (WHERE v.parameter_id='gnss.latitude') AS lat,
              max(v.value) FILTER (WHERE v.parameter_id='gnss.longitude') AS lon,
              max(v.value) FILTER (WHERE v.parameter_id='gnss.speed') AS speed,
              max(v.value) FILTER (WHERE v.parameter_id='gnss.horizontal_accuracy') AS acc
            FROM v1_records r LEFT JOIN v1_values v ON v.record_id=r.record_id
              AND v.parameter_id IN ('gnss.latitude','gnss.longitude','gnss.speed','gnss.horizontal_accuracy')
            WHERE r.vehicle_id=%(v)s AND r.kind='observation' AND r.sensor_kind='gnss' AND {_cls(data)}
              AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
              AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
            GROUP BY r.record_id ORDER BY r.run_id, r.captured_at, r.record_id LIMIT %(lim)s""",
        {"v": vid, "lo": lo, "hi": hi, "run": run_id, "lim": limit + 1}).fetchall()
    return rows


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
