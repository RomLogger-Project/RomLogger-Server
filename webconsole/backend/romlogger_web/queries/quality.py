"""Data quality of a target: sampling period, gaps, coverage, upload delay, missing values.

Definitions (all from raw observations of ONE data class; nothing is filled in)
- stream: observations of one sensor_kind (ecu / gnss / imu). Intervals are measured
  between consecutive observations of the same run AND segment (a new run or
  segment starts a new chain; that boundary is not counted as an interval).
- period: median / p95 / max of those intervals.
- gap interval: an interval longer than ``GAP_FACTOR`` x the stream's median
  interval (and at least ``GAP_MIN_S``). Reported as count and total seconds.
- continuity: (sum of intervals that are not gaps) / (sum of all intervals), i.e. the
  share of the stream's own time span that was sampled at its normal rate.
- coverage: (sum of intervals that are not gaps) / (target window length).
- delay: received_at - captured_at. It includes the device clock offset; negative
  values mean the device clock was ahead and are counted, not hidden.
- missing: per parameter, observations of a revision declaring it without a value.
"""
from __future__ import annotations

from uuid import UUID

from .analysis import Target, _profs_cache
from .common import _cls, _iso
from .logs import markers

GAP_FACTOR = 3.0
GAP_MIN_S = 0.5
MARKER_LIMIT = 5000
RULES = {"gap_factor": GAP_FACTOR, "gap_min_s": GAP_MIN_S,
         "interval_scope": "same run and segment", "delay": "received_at - captured_at"}


def _f(x):
    return None if x is None else float(x)


def _streams(conn, vid, t: Target, data: str, kinds: list[str]) -> list[dict]:
    # One statement per sensor kind keeps each statement well inside the 5 s timeout
    # on long, high-rate windows (the sorts are per stream).
    rows = []
    for sk in kinds:
        rows.extend(_stream_rows(conn, vid, t, data, sk))
    return _shape(rows, t)


def _stream_rows(conn, vid, t: Target, data: str, sk: str) -> list:
    return conn.execute(
        f"""WITH o AS (
              SELECT COALESCE(r.sensor_kind, 'ecu') AS sk, r.run_id, r.segment_id, r.captured_at,
                extract(epoch FROM r.captured_at - lag(r.captured_at) OVER (
                  PARTITION BY r.run_id, r.segment_id ORDER BY r.captured_at, r.record_id))::float8 AS dt,
                extract(epoch FROM r.received_at - r.captured_at)::float8 AS lat
              FROM v1_records r
              WHERE r.vehicle_id=%(v)s AND r.kind='observation' AND {_cls(data)}
                AND COALESCE(r.sensor_kind, 'ecu') = %(sk)s
                AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
                AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)),
            m AS (SELECT sk, percentile_cont(0.5) WITHIN GROUP (ORDER BY dt) AS p50 FROM o
                  WHERE dt IS NOT NULL GROUP BY sk),
            g AS (SELECT o.*, m.p50, GREATEST(m.p50 * %(gf)s, %(gmin)s) AS thr
                  FROM o LEFT JOIN m USING (sk))
            SELECT sk, count(*) AS n, count(DISTINCT run_id) AS runs, count(DISTINCT segment_id) AS segments,
              min(captured_at) AS first, max(captured_at) AS last,
              max(p50) AS p50, max(thr) AS thr,
              percentile_cont(0.95) WITHIN GROUP (ORDER BY dt) AS p95, max(dt) AS dt_max,
              count(dt) AS intervals, sum(dt) AS span_s,
              count(*) FILTER (WHERE dt > thr) AS gaps, COALESCE(sum(dt) FILTER (WHERE dt > thr), 0) AS gap_s,
              count(*) FILTER (WHERE dt = 0) AS same_time,
              count(lat) AS lat_n, percentile_cont(0.5) WITHIN GROUP (ORDER BY lat) AS lat_p50,
              percentile_cont(0.95) WITHIN GROUP (ORDER BY lat) AS lat_p95,
              max(lat) AS lat_max, min(lat) AS lat_min, count(*) FILTER (WHERE lat < 0) AS lat_neg
            FROM g GROUP BY sk ORDER BY sk""",
        {"v": vid, "lo": t.lo, "hi": t.hi, "run": t.run_id, "gf": GAP_FACTOR, "gmin": GAP_MIN_S, "sk": sk}).fetchall()


def _shape(rows, t: Target) -> list[dict]:
    window_s = (t.hi - t.lo).total_seconds()
    out = []
    for r in rows:
        span = _f(r["span_s"]) or 0.0
        normal = span - _f(r["gap_s"])
        out.append({
            "sensor_kind": r["sk"], "observations": r["n"], "runs": r["runs"], "segments": r["segments"],
            "first": _iso(r["first"]), "last": _iso(r["last"]),
            "period_s": {"median": _f(r["p50"]), "p95": _f(r["p95"]), "max": _f(r["dt_max"])},
            "rate_hz": None if not r["p50"] else 1.0 / float(r["p50"]),
            "intervals": r["intervals"], "same_time_intervals": r["same_time"],
            "gap_threshold_s": _f(r["thr"]), "gap_intervals": r["gaps"], "gap_seconds": _f(r["gap_s"]),
            "continuity": None if span <= 0 else normal / span,
            "coverage": None if window_s <= 0 or not r["intervals"] else normal / window_s,
            "delay_s": None if not r["lat_n"] else {
                "median": _f(r["lat_p50"]), "p95": _f(r["lat_p95"]), "max": _f(r["lat_max"]),
                "min": _f(r["lat_min"]), "negative": r["lat_neg"], "count": r["lat_n"]},
        })
    return out


def _missing(conn, vid, t: Target, data: str, profs: dict) -> list[dict]:
    """Per (parameter, unit): present / declared counts over the target's observations."""
    p = {"v": vid, "lo": t.lo, "hi": t.hi, "run": t.run_id}
    where = f"""r.vehicle_id=%(v)s AND r.kind='observation' AND {_cls(data)}
        AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
        AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)"""
    per_rev = {row["prid"]: row["n"] for row in conn.execute(
        f"""SELECT r.profile_revision_id AS prid, count(*) AS n FROM v1_records r
            WHERE {where} GROUP BY 1""", p)}
    present = {(row["prid"], row["pid"]): row["n"] for row in conn.execute(
        f"""SELECT r.profile_revision_id AS prid, v.parameter_id AS pid, count(*) AS n
            FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id
            WHERE {where} GROUP BY 1, 2""", p)}
    agg: dict = {}
    for prid, n in per_rev.items():
        prof = profs.get(prid)
        if not prof:
            continue
        for pid, (name, unit) in prof["params"].items():
            a = agg.setdefault((pid, unit), {"parameter_id": pid, "name": name, "unit": unit,
                                             "sensor_kind": prof["sensor_kind"], "declared": 0, "present": 0})
            a["declared"] += n
            a["present"] += present.get((prid, pid), 0)
            a["name"] = name or a["name"]
    out = []
    for a in agg.values():
        a["missing"] = a["declared"] - a["present"]
        a["missing_ratio"] = a["missing"] / a["declared"] if a["declared"] else None
        out.append(a)
    out.sort(key=lambda a: (-(a["missing_ratio"] or 0), a["sensor_kind"], a["parameter_id"]))
    return out


def quality(conn, vid: UUID, targets: list[Target], data: str) -> dict:
    profs_of = _profs_cache(conn, vid)
    out = []
    for t in targets:
        if t.empty:
            out.append({"target": t.key, "streams": [], "parameters": [], "markers": [],
                        "missing_reason": "empty_target"})
            continue
        ms = markers(conn, vid, run_id=t.run_id, lo=t.lo, hi=t.hi, data=data, limit=MARKER_LIMIT + 1)
        truncated = len(ms) > MARKER_LIMIT
        ms = ms[:MARKER_LIMIT]
        mk: dict = {}
        for m in ms:
            key = f"{m['kind']}:{m['event_type'] or '-'}"
            e = mk.setdefault(key, {"kind": m["kind"], "event_type": m["event_type"], "count": 0, "unknown_class": 0})
            e["count"] += 1
            e["unknown_class"] += m["data"] == "unknown"
        profs = profs_of(t)
        kinds = sorted({p["sensor_kind"] for p in profs.values()} | {"ecu"})
        streams = _streams(conn, vid, t, data, kinds)
        out.append({"target": t.key, "streams": streams,
                    "parameters": _missing(conn, vid, t, data, profs),
                    "markers": sorted(mk.values(), key=lambda e: (e["kind"], e["event_type"] or "")),
                    "markers_truncated": truncated, "window_s": (t.hi - t.lo).total_seconds(),
                    "missing_reason": None if streams else "no_observations"})
    return {"targets": [t.describe() for t in targets], "data": data, "rules": RULES, "by_target": out}
