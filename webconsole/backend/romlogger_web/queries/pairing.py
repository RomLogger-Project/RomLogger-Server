"""Pairing of two parameters for scatter plots, without inventing values.

Parameters are logged on independent clocks (ECU, GNSS and IMU are separate
streams; ECU items of one record share a timestamp). A pair is made only from two
REAL samples: for every x sample the nearest y sample of the SAME run whose
captured_at differs by at most ``tolerance_ms``. No interpolation, no carrying the
last value forward; an x sample without such a y sample is reported as unpaired.
A y sample may serve more than one x sample (when y is slower); that is reported
as ``y_reused`` so the reader can see it.
"""
from __future__ import annotations

from bisect import bisect_left
from uuid import UUID

from ..db import DataError
from .analysis import Target, _profs_cache, scope_sql, unit_groups
from .common import RECORD_VALUES

MAX_RAW_PER_PARAM = 200_000     # raw samples fetched per parameter and target
MAX_RAW_PER_REQUEST = 400_000   # all fetches of one request together (memory/time bound)
MAX_SCATTER_POINTS = 5_000      # points returned per target (deterministic stride)
MAX_TOLERANCE_MS = 5_000
PAIRING_RULE = "nearest_within_tolerance_same_run"


def pair_nearest(xs: list, ys: list, tol_ms: float) -> dict:
    """xs, ys: lists of (t_ms, value, run) sorted by t. Pure function.

    Returns pairs [(x, y, dt_ms)] where dt = t_y - t_x, plus counters.
    Ties (same distance before/after) take the earlier y sample."""
    by_run: dict = {}
    for i, (t, v, run) in enumerate(ys):
        by_run.setdefault(run, ([], []))
        by_run[run][0].append(t)
        by_run[run][1].append((i, v))
    pairs, used = [], set()
    for t, x, run in xs:
        ts_vs = by_run.get(run)
        if not ts_vs:
            continue
        ts, vs = ts_vs
        k = bisect_left(ts, t)
        best = None
        for j in (k - 1, k):
            if 0 <= j < len(ts):
                d = abs(ts[j] - t)
                if d <= tol_ms and (best is None or d < abs(ts[best] - t)):
                    best = j
        if best is None:
            continue
        yi, y = vs[best]
        used.add(yi)
        pairs.append((x, y, ts[best] - t))
    dts = sorted(abs(p[2]) for p in pairs)
    return {"pairs": pairs, "x_count": len(xs), "y_count": len(ys), "paired": len(pairs),
            "unpaired_x": len(xs) - len(pairs), "y_used": len(used), "y_reused": len(pairs) - len(used),
            "dt_abs_ms": None if not dts else {"median": dts[len(dts) // 2], "max": dts[-1]}}


def stride_sample(items: list, limit: int) -> tuple[list, int]:
    """Every k-th item so that at most ``limit`` remain (deterministic, keeps order)."""
    if len(items) <= limit:
        return items, 1
    k = -(-len(items) // limit)
    return items[::k], k


def _fetch(conn, vid, t: Target, prids, pid, data, limit: int) -> list:
    """Raw samples, failing (not truncating) when more than ``limit`` exist."""
    p = {"v": vid, "lo": t.lo, "hi": t.hi, "run": t.run_id, "prids": prids, "pid": pid, "lim": limit + 1}
    rows = conn.execute(
        f"""SELECT extract(epoch FROM r.captured_at)::float8 * 1000 AS t, v.value, r.run_id
            FROM v1_records r JOIN {RECORD_VALUES} ON v.parameter_id=%(pid)s
            WHERE {scope_sql(data)} ORDER BY r.captured_at, r.record_id LIMIT %(lim)s""", p).fetchall()
    if len(rows) > limit:
        raise DataError(422, "range_too_large",
                        f"{pid} の値が多すぎます（1 回の要求で合計 {MAX_RAW_PER_REQUEST:,} 件まで）。"
                        "対象の数を減らすか、run や時間範囲を絞ってください")
    return [(r["t"], r["value"], r["run_id"]) for r in rows]


def _axis(pid, groups):
    if not groups:
        return {"parameter_id": pid, "name": None, "unit": None, "sensor_kind": None}
    unit, g = next(iter(groups.items()))
    return {"parameter_id": pid, "name": g["name"], "unit": unit, "sensor_kind": g["sensor_kind"]}


def pairs(conn, vid: UUID, x: str, y: str, targets: list[Target], data: str, tol_ms: int) -> dict:
    profs_of = _profs_cache(conn, vid)
    out, x_axis, y_axis = [], None, None
    budget = MAX_RAW_PER_REQUEST
    for t in targets:
        cell = {"target": t.key, "points": [], "sampled": False, "stride": 1, "missing_reason": None,
                "x_count": 0, "y_count": 0, "paired": 0, "unpaired_x": 0, "y_used": 0, "y_reused": 0,
                "dt_abs_ms": None}
        if t.empty:
            out.append({**cell, "missing_reason": "empty_target"})
            continue
        profs = profs_of(t)
        gx, gy = unit_groups(profs, x), unit_groups(profs, y)
        x_axis = x_axis or (_axis(x, gx) if gx else None)
        y_axis = y_axis or (_axis(y, gy) if gy else None)
        if not gx or not gy:
            out.append({**cell, "missing_reason": "not_defined"})
            continue
        if len(gx) > 1 or len(gy) > 1:
            # a scatter needs one unit per axis; never convert or merge units
            out.append({**cell, "missing_reason": "unit_conflict"})
            continue
        (ux, gxx), (uy, gyy) = next(iter(gx.items())), next(iter(gy.items()))
        if (x_axis and x_axis["unit"] != ux) or (y_axis and y_axis["unit"] != uy):
            out.append({**cell, "missing_reason": "unit_conflict"})
            continue
        xs = _fetch(conn, vid, t, gxx["prids"], x, data, min(MAX_RAW_PER_PARAM, budget))
        budget -= len(xs)
        ys = _fetch(conn, vid, t, gyy["prids"], y, data, min(MAX_RAW_PER_PARAM, budget))
        budget -= len(ys)
        res = pair_nearest(xs, ys, tol_ms)
        pts, k = stride_sample(res.pop("pairs"), MAX_SCATTER_POINTS)
        cell.update(res)
        cell.update({"points": [[a, b, round(d, 1)] for a, b, d in pts], "sampled": k > 1, "stride": k,
                     "missing_reason": None if res["paired"] else
                     ("no_values_in_range" if not xs or not ys else "no_pairs_within_tolerance")})
        out.append(cell)
    return {"x": x_axis or _axis(x, {}), "y": y_axis or _axis(y, {}),
            "targets": [t.describe() for t in targets], "data": data, "tolerance_ms": tol_ms,
            "pairing": PAIRING_RULE, "time_basis": "captured", "by_target": out}
