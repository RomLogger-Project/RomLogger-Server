"""Time series for the analysis screen (downsampling, breaks, statistics)."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes)
from .analysis import target_profiles, unit_groups
from .logs import markers


# ---------------------------------------------------------------------- series

def _scope(data: str) -> str:
    return f"""r.vehicle_id=%(v)s AND r.kind='observation' AND {_cls(data)}
      AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
      AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
      AND r.profile_revision_id = ANY(%(prids)s::uuid[])"""


# prepare=False below: after a few calls psycopg prepares a statement and PostgreSQL may switch
# to a plan that ignores the number of parameters and the length of the range (2-3 x slower).
# The values come from the received record itself, not from v1_values: its rows are spread over the
# whole table, so one drive meant reading most of it (tens of seconds when not in memory). The
# records of a drive lie next to each other. Ingest writes both from the same list.
_JOIN = """v1_records r CROSS JOIN LATERAL jsonb_to_recordset(r.payload->'values')
    AS v(parameter_id text, value float8)"""
_WANTED = "v.parameter_id = ANY(%(pids)s::text[])"


def _items(wanted, only) -> dict:
    """(profile revision, parameter) -> index of the item it belongs to."""
    return {(prid, wanted[i][0]): i for i in only for prid in wanted[i][2]["prids"]}


def _bucket_rows(conn, data: str, xcol: str, params: dict, wanted, spans: dict, nb: int) -> dict:
    """item -> rows per (time bucket, segment) in time order, with the first sample holding
    the minimum and the maximum. min/max of arrays instead of ordered aggregates: no sort of
    every value, and PostgreSQL can use parallel workers."""
    if not spans:
        return {}
    e = f"date_part('epoch', {xcol})"          # float8; extract() goes through numeric and is slower
    e0 = min(first for _, first, _ in spans.values()).timestamp()
    e1 = max(last for _, _, last in spans.values()).timestamp() + 0.001
    item = _items(wanted, spans)
    out: dict = {}
    for r in conn.execute(
            f"""SELECT r.profile_revision_id AS prid, v.parameter_id AS pid, r.segment_id AS seg,
                  count(*) AS n, sum(v.value) AS total, min({xcol}) AS first, max({xcol}) AS last,
                  min({e}) AS emin, max({e}) AS emax,
                  min(ARRAY[v.value, {e}]) AS lo, max(ARRAY[v.value, -{e}]) AS hi
                FROM {_JOIN} WHERE {_scope(data)} AND {_WANTED}
                GROUP BY 1, 2, 3, width_bucket({e}, %(e0)s, %(e1)s, %(nb)s)
                ORDER BY emin""",
            {**params, "nb": nb, "e0": e0, "e1": e1, "pids": sorted({pid for _, pid in item})},
            prepare=False):
        i = item.get((r["prid"], r["pid"]))
        if i is not None:
            out.setdefault(i, []).append({
                **r, "vlo": r["lo"][0], "elo": r["lo"][1], "vhi": r["hi"][0], "ehi": -r["hi"][1]})
    return out


def _raw_rows(conn, data: str, xcol: str, params: dict, wanted, only: list[int]) -> dict:
    """item -> every sample in time order (for the items with few enough values)."""
    if not only:
        return {}
    item = _items(wanted, only)
    out: dict = {i: [] for i in only}
    for r in conn.execute(
            f"""SELECT r.profile_revision_id AS prid, v.parameter_id AS pid, {xcol} AS t, v.value,
                  r.run_id, r.segment_id
                FROM {_JOIN} WHERE {_scope(data)} AND {_WANTED} ORDER BY {xcol}, r.record_id""",
            {**params, "pids": sorted({pid for _, pid in item})},
            prepare=False):
        i = item.get((r["prid"], r["pid"]))
        if i is not None:
            out[i].append(r)
    return out


def series(conn, s: Settings, vid: UUID, pids: list[str], lo: datetime, hi: datetime,
           data: str, run_id: UUID | None, basis: str, max_points: int) -> dict:
    """All requested parameters are read together: the records of the range are scanned a
    fixed number of times (at most three), however many parameters are shown."""
    profs = target_profiles(conn, vid, run_id)
    xcol = "r.received_at" if basis == "received" else "r.captured_at"
    # received_at is the upload batch time: time breaks would cut every batch, so on
    # that axis only run/segment changes break the line.
    brk = s.series_break_seconds if basis != "received" else 10 ** 9
    # one item per (parameter, unit)
    wanted = [(pid, unit, g) for pid in pids for unit, g in unit_groups(profs, pid).items()]
    params = {"v": vid, "lo": lo, "hi": hi, "run": run_id,
              "prids": list({p for _, _, g in wanted for p in g["prids"]})}
    records = {r["prid"]: r for r in conn.execute(
        f"""SELECT r.profile_revision_id AS prid, count(*) AS n, min({xcol}) AS first, max({xcol}) AS last
            FROM v1_records r WHERE {_scope(data)} GROUP BY 1""", params, prepare=False)} if wanted else {}

    spans = {}          # item -> (records, first, last), only where there are any
    for i, (_, _, g) in enumerate(wanted):
        own = [records[p] for p in g["prids"] if p in records]
        if own:
            spans[i] = (sum(r["n"] for r in own), min(r["first"] for r in own), max(r["last"] for r in own))
    buckets = _bucket_rows(conn, data, xcol, params, wanted, spans, max(1, max_points // 2))
    counts = {i: sum(r["n"] for r in rows) for i, rows in buckets.items()}
    raw = _raw_rows(conn, data, xcol, params, wanted, [i for i, n in counts.items() if n <= max_points])

    out, notes = [], []
    for pid in pids:
        produced = []
        for i, (p, unit, g) in enumerate(wanted):
            if p != pid:
                continue
            rows, n = buckets.get(i, []), counts.get(i, 0)
            produced.append({
                "parameter_id": pid, "name": g["name"], "unit": unit, "sensor_kind": g["sensor_kind"],
                "data": data, "raw_count": n, "downsampled": n > max_points,
                "points": _with_breaks(raw[i], brk) if i in raw else _bucket_points(rows, brk),
                "stats": {"count": n, "min": min((r["vlo"] for r in rows), default=None),
                          "max": max((r["vhi"] for r in rows), default=None),
                          "mean": math.fsum(r["total"] for r in rows) / n if n else None,
                          "first": _iso(min((r["first"] for r in rows), default=None)),
                          "last": _iso(max((r["last"] for r in rows), default=None)),
                          "missing_count": (spans[i][0] if i in spans else 0) - n},
                "missing_reason": None if n else "no_values_in_range"})
        if not produced:
            out.append({"parameter_id": pid, "name": None, "unit": None, "sensor_kind": None,
                        "data": data, "points": [], "raw_count": 0, "downsampled": False,
                        "stats": None, "missing_reason": "not_defined"})
            continue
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
