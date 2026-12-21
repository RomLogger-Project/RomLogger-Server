"""Analysis queries shared by compare / distribution / pairing / quality.

A *target* is what one column of a comparison shows: a run, a local calendar day or
an explicit UTC range. Every statistic is computed from the raw values of one data
class (real or synthetic, never both) and one unit (a parameter whose unit differs
between profile revisions gives one row per unit; values are never converted).
Missing values stay missing: they are counted, never filled.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .catalog import profiles
from .common import _cls, _iso

# Limits of the analysis endpoints (kept here so the feature is self-contained).
MAX_TARGETS = 4
MAX_HIST_BINS = 200
DEFAULT_HIST_BINS = 40
PERCENTILES = (0.05, 0.25, 0.5, 0.75, 0.95)


@dataclass(frozen=True)
class Target:
    """One comparison column. ``lo``/``hi`` are a half-open UTC window."""
    key: str            # the request token, e.g. "run:<uuid>" / "day:2026-12-10"
    kind: str           # run | day | range
    lo: datetime | None
    hi: datetime | None
    run_id: UUID | None = None
    label: str = ""

    @property
    def empty(self) -> bool:
        return self.lo is None

    def describe(self) -> dict:
        return {"key": self.key, "kind": self.kind, "label": self.label,
                "run_id": None if self.run_id is None else str(self.run_id),
                "window": None if self.lo is None else {"from": _iso(self.lo), "to": _iso(self.hi)}}


# ----------------------------------------------------------------- unit groups

def target_profiles(conn, vid: UUID, run_id: UUID | None) -> dict:
    """Profile revisions of the vehicle (only those used by the run, if given)."""
    profs = profiles(conn, vid)
    if run_id is not None:
        used = {r["profile_revision_id"] for r in conn.execute(
            "SELECT DISTINCT profile_revision_id FROM v1_segments WHERE run_id=%s", (run_id,))}
        profs = {k: p for k, p in profs.items() if k in used}
    return profs


def unit_groups(profs: dict, pid: str) -> dict:
    """unit -> {prids, name, sensor_kind} for the revisions that declare pid.
    The name of the latest revision (profiles are ordered by created_at) wins."""
    groups: dict = {}
    for prid, p in profs.items():
        if pid in p["params"]:
            name, unit = p["params"][pid]
            g = groups.setdefault(unit, {"prids": [], "name": name, "sensor_kind": p["sensor_kind"]})
            g["prids"].append(prid)
            g["name"] = name
    return groups


def scope_sql(data: str) -> str:
    """WHERE fragment for observations of one target and one unit group (fixed SQL)."""
    return f"""r.vehicle_id=%(v)s AND r.kind='observation' AND {_cls(data)}
      AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
      AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
      AND r.profile_revision_id = ANY(%(prids)s::uuid[])"""


def _params(vid, t: Target, prids, pid) -> dict:
    return {"v": vid, "lo": t.lo, "hi": t.hi, "run": t.run_id, "prids": prids, "pid": pid}


def _f(x):
    return None if x is None else float(x)


# ----------------------------------------------------------------- statistics

def value_stats(conn, vid: UUID, t: Target, prids: list, pid: str, data: str) -> dict:
    """count/min/max/mean/stddev/percentiles of the raw values, and the missing count
    (observations of a revision declaring pid that carry no value for it)."""
    sc = scope_sql(data)
    p = _params(vid, t, prids, pid)
    # one scan: LEFT JOIN keeps observations without a value (v1_values PK is
    # (record_id, parameter_id), so at most one value per observation)
    st = conn.execute(
        f"""SELECT count(v.value) AS n, count(*) - count(v.value) AS missing,
               min(v.value) AS lo, max(v.value) AS hi, avg(v.value) AS mean,
               stddev_samp(v.value) AS sd,
               percentile_cont(%(pct)s::float8[]) WITHIN GROUP (ORDER BY v.value) AS q,
               min(r.captured_at) FILTER (WHERE v.value IS NOT NULL) AS first,
               max(r.captured_at) FILTER (WHERE v.value IS NOT NULL) AS last
            FROM v1_records r LEFT JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=%(pid)s
            WHERE {sc}""", {**p, "pct": list(PERCENTILES)}).fetchone()
    missing = st["missing"]
    q = st["q"] or [None] * len(PERCENTILES)
    return {"count": st["n"], "missing_count": missing,
            "missing_ratio": None if st["n"] + missing == 0 else missing / (st["n"] + missing),
            "min": _f(st["lo"]), "max": _f(st["hi"]), "mean": _f(st["mean"]), "stddev": _f(st["sd"]),
            "p05": _f(q[0]), "p25": _f(q[1]), "median": _f(q[2]), "p75": _f(q[3]), "p95": _f(q[4]),
            "first": _iso(st["first"]), "last": _iso(st["last"])}


def _rows_by_unit(conn, vid, targets, pid, profs_of):
    """unit -> (name, sensor_kind, {target.key: prids}) over all targets."""
    rows: dict = {}
    for t in targets:
        if t.empty:
            continue
        for unit, g in unit_groups(profs_of(t), pid).items():
            r = rows.setdefault(unit, {"name": g["name"], "sensor_kind": g["sensor_kind"], "prids": {}})
            r["prids"][t.key] = g["prids"]
            r["name"] = g["name"] or r["name"]
    return rows


def _profs_cache(conn, vid):
    cache: dict = {}

    def get(t: Target):
        k = t.run_id
        if k not in cache:
            cache[k] = target_profiles(conn, vid, t.run_id)
        return cache[k]
    return get


def compare(conn, vid: UUID, pids: list[str], targets: list[Target], data: str) -> dict:
    """Statistics of each parameter in each target, side by side (one row per unit)."""
    profs_of = _profs_cache(conn, vid)
    out, notes = [], []
    for pid in pids:
        rows = _rows_by_unit(conn, vid, targets, pid, profs_of)
        if not rows:
            out.append({"parameter_id": pid, "name": None, "unit": None, "sensor_kind": None,
                        "missing_reason": "not_defined",
                        "by_target": [{"target": t.key, "stats": None,
                                       "missing_reason": "empty_target" if t.empty else "not_defined"}
                                      for t in targets]})
            continue
        if len(rows) > 1:
            notes.append(f"unit_conflict:{pid}")
        for unit, r in rows.items():
            cells = []
            for t in targets:
                prids = r["prids"].get(t.key)
                if t.empty:
                    cells.append({"target": t.key, "stats": None, "missing_reason": "empty_target"})
                elif not prids:
                    cells.append({"target": t.key, "stats": None, "missing_reason": "not_defined"})
                else:
                    st = value_stats(conn, vid, t, prids, pid, data)
                    cells.append({"target": t.key, "stats": st,
                                  "missing_reason": None if st["count"] else "no_values_in_range"})
            out.append({"parameter_id": pid, "name": r["name"], "unit": unit,
                        "sensor_kind": r["sensor_kind"], "missing_reason": None, "by_target": cells})
    return {"targets": [t.describe() for t in targets], "data": data, "rows": out, "notes": notes}


# ----------------------------------------------------------------- histogram

def bin_edges(lo: float, hi: float, bins: int) -> list[float]:
    """Equal-width edges; a constant series gets one bin of width 1 around its value."""
    if hi <= lo:
        return [lo - 0.5, lo + 0.5]
    w = (hi - lo) / bins
    return [lo + i * w for i in range(bins)] + [hi]


def _cell_reason(t: Target, stats: dict) -> str:
    if t.empty:
        return "empty_target"
    return "not_defined" if t.key not in stats else "no_values_in_range"


def histogram(conn, vid: UUID, pid: str, targets: list[Target], data: str, bins: int) -> dict:
    """Distribution of one parameter per target, with the SAME bin edges for every
    target of a unit so that the bars are comparable. Counts only raw values."""
    profs_of = _profs_cache(conn, vid)
    rows = _rows_by_unit(conn, vid, targets, pid, profs_of)
    groups = []
    for unit, r in rows.items():
        stats = {}
        for t in targets:
            prids = r["prids"].get(t.key)
            if prids and not t.empty:
                stats[t.key] = value_stats(conn, vid, t, prids, pid, data)
        have = [s for s in stats.values() if s["count"]]
        if not have:
            groups.append({"unit": unit, "name": r["name"], "sensor_kind": r["sensor_kind"], "edges": [],
                           "by_target": [{"target": t.key, "counts": [], "stats": stats.get(t.key),
                                          "missing_reason": _cell_reason(t, stats)} for t in targets]})
            continue
        lo = min(s["min"] for s in have)
        hi = max(s["max"] for s in have)
        edges = bin_edges(lo, hi, bins if hi > lo else 1)
        nb = len(edges) - 1
        cells = []
        for t in targets:
            st = stats.get(t.key)
            if not st or not st["count"]:
                cells.append({"target": t.key, "counts": [], "stats": st, "missing_reason": _cell_reason(t, stats)})
                continue
            p = _params(vid, t, r["prids"][t.key], pid)
            # width_bucket: values == hi fall in bucket nb+1 -> clamp into the last bin
            got = conn.execute(
                f"""SELECT least(greatest(width_bucket(v.value, %(e0)s, %(e1)s, %(nb)s), 1), %(nb)s) AS b,
                           count(*) AS n
                    FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=%(pid)s
                    WHERE {scope_sql(data)} GROUP BY 1""",
                {**p, "e0": edges[0], "e1": edges[-1], "nb": nb}).fetchall()
            counts = [0] * nb
            for g in got:
                counts[g["b"] - 1] += g["n"]
            cells.append({"target": t.key, "counts": counts, "stats": st, "missing_reason": None})
        groups.append({"unit": unit, "name": r["name"], "sensor_kind": r["sensor_kind"],
                       "edges": edges, "by_target": cells})
    return {"parameter_id": pid, "targets": [t.describe() for t in targets], "data": data, "bins": bins,
            "groups": groups, "notes": [f"unit_conflict:{pid}"] if len(rows) > 1 else [],
            "missing_reason": None if rows else "not_defined"}
