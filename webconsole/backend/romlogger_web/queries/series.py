"""Time series for the analysis screen (downsampling, breaks, statistics)."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes)
from .catalog import profiles
from .logs import markers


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
