"""Whole-drive analysis in few calls: ``get_drive_report`` and ``find_moments``.

An assistant that pages through raw rows needs hundreds of calls for one drive. These two
functions answer "how was the drive" and "when did X happen, and what else was going on" in one
call each. Contract: docs/interfaces/read_model_v1.md §8.

Everything here is pure (arguments, slicing, result shape) and shared by the PostgreSQL
implementation and ``MockReadModel``; they only supply the grouped rows.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from . import _common as c

BUCKET_SECONDS = 10                       # v1_value_buckets
REPORT_MAX_RANGE = timedelta(days=92)
REPORT_MAX_RUNS = 50
POINTS_DEFAULT, POINTS_MAX = 40, 200
MAX_CELLS = 1500                          # parameters x slices; keeps one answer readable by an LLM

MAX_CONDITIONS = 4
OPS = {"<": "<", "<=": "<=", ">": ">", ">=": ">="}
MOMENTS_DEFAULT, MOMENTS_MAX = 20, 50
MAX_CANDIDATE_BUCKETS = 180               # half an hour of capture time examined per call
AROUND_DEFAULT, AROUND_MAX = 1.0, 10.0
MERGE_GAP_DEFAULT, MERGE_GAP_MAX = 2.0, 60.0
CONTEXT_MAX_SECONDS = 60
MAX_CONTEXT_IDS = 30

NOTE_POSITION = "latitude/longitude are left out unless named in parameter_ids"
NOTE_POSITION_HIDDEN = "latitude/longitude of this vehicle are not shared with this account"
NOTE_CONSTANT = "series is null where the value never changed (min = max)"
NOTE_FEWER_POINTS = "fewer points than requested to keep the answer small; name fewer parameter_ids for finer steps"
NOTE_PARAMETERS = f"only the first {c.MAX_PARAMETER_IDS} parameters are included"
NOTE_EDGES = f"from/to are widened to full {BUCKET_SECONDS} s steps"
NOTE_CONTEXT = f"values cover only the first {CONTEXT_MAX_SECONDS} s of longer moments"
NOTE_NOT_TOGETHER = "conditions match only when all their parameters are in the same observation"


def floor_bucket(at: datetime) -> datetime:
    return datetime.fromtimestamp(at.timestamp() // BUCKET_SECONDS * BUCKET_SECONDS, timezone.utc)


def _number(x: float) -> float:
    """Five significant digits: enough to read, short to send."""
    x = float(f"{x:.5g}")
    return int(x) if x == int(x) else x


def _scope(principal, args: dict, now: datetime) -> dict:
    vid = c.authorize_vehicle(principal, args.get("vehicle_id"))
    start, end = c.parse_time(args.get("from"), "from"), c.parse_time(args.get("to"), "to")
    if start is not None and end is not None and start >= end:
        raise c.invalid("from", "from must be before to")
    runs = c.parse_uuid_list(args.get("run_ids"), "run_ids")
    if len(runs) > REPORT_MAX_RUNS:
        raise c.ReadError("limit_exceeded", "too many run_ids", {"field": "run_ids", "max": REPORT_MAX_RUNS})
    if not runs and (start is not None or end is not None):
        end = end or now
        start = start or end - REPORT_MAX_RANGE
        if end - start > REPORT_MAX_RANGE:
            raise c.ReadError("limit_exceeded", "time range exceeds 92 days",
                              {"field": "from", "max": REPORT_MAX_RANGE.days})
    return {"vehicle_id": vid, "run_ids": runs, "from": start, "to": end,
            "position_hidden": principal.hides_position(vid),
            "newest": not runs and start is None,
            "include_synthetic": c.parse_bool(args.get("include_synthetic"), "include_synthetic")}


# ---- drive checks (drive_checks.py) ------------------------------------------------
NOTE_CHECKS = ("fixed rules from published reference values for US Subaru EJ engines, not a diagnosis; "
               "whether they fit this car is not confirmed")


def parse_check(principal, args: dict) -> dict:
    vid = c.authorize_vehicle(principal, args.get("vehicle_id"))
    c.check_keys(args, {"vehicle_id", "run_id", "include_synthetic"})
    raw = args.get("run_id")
    return {"vehicle_id": vid, "run_id": None if raw is None else c.parse_uuid(raw, "run_id"),
            "include_synthetic": c.parse_bool(args.get("include_synthetic"), "include_synthetic")}


def build_check(run: dict | None, result: dict | None) -> dict:
    """run: {run_id, first, last, synthetic}. No run: nothing was measured (yet)."""
    if run is None:
        return {"run": None, "findings": [], "checks": [], "not_judged": [], "wrong_readings": [],
                "truncated": False, "notes": [NOTE_CHECKS]}
    return {"run": {"run_id": str(run["run_id"]), "from": c.iso(run["first"]), "to": c.iso(run["last"]),
                    "synthetic": run["synthetic"]}, **result, "notes": [NOTE_CHECKS]}


# ---- drive report ---------------------------------------------------------------
def parse_report(principal, args: dict, now: datetime) -> dict:
    q = _scope(principal, args, now)
    c.check_keys(args, {"vehicle_id", "run_ids", "from", "to", "parameter_ids", "points", "include_synthetic"})
    q["parameter_ids"] = c.parse_parameter_ids(args.get("parameter_ids"), "parameter_ids", 0)
    c.check_position(principal, q["vehicle_id"], q["parameter_ids"])
    q["points"] = c.parse_int(args.get("points"), "points", POINTS_DEFAULT, 0, POINTS_MAX)
    return q


def plan_report(q: dict, spans: list, profiles: dict) -> dict:
    """spans: [{run_id, segment_id, profile_revision_id, first, last}] -> parameters and slices.

    Slices have one width; each run starts a new one, so time without a recording takes none."""
    runs: dict = {}
    for s in sorted(spans, key=lambda s: (s["first"], str(s["segment_id"]))):
        runs.setdefault(s["run_id"], []).append(s)
    if len(runs) > REPORT_MAX_RUNS:
        raise c.ReadError("limit_exceeded", "too many runs in the range; narrow from/to",
                          {"field": "from", "max": REPORT_MAX_RUNS})
    notes, declared = [], {}
    for s in spans:
        declared.update(dict.fromkeys(profiles[s["profile_revision_id"]]["params"]))
    if q["parameter_ids"]:
        pids = q["parameter_ids"]
    else:
        pids = sorted(set(declared) - c.POSITION_IDS)
        if set(declared) & c.POSITION_IDS:
            notes.append(NOTE_POSITION_HIDDEN if q["position_hidden"] else NOTE_POSITION)
        if len(pids) > c.MAX_PARAMETER_IDS:
            pids = pids[:c.MAX_PARAMETER_IDS]
            notes.append(NOTE_PARAMETERS)
    if q["from"] is not None or q["to"] is not None:
        notes.append(NOTE_EDGES)
    bounds = {rid: (floor_bucket(min(s["first"] for s in segs)),
                    floor_bucket(max(s["last"] for s in segs)) + timedelta(seconds=BUCKET_SECONDS))
              for rid, segs in runs.items()}
    points = q["points"]
    allowed = max(1, MAX_CELLS // max(1, len(pids)))
    if points > allowed:
        points = allowed
        notes.append(NOTE_FEWER_POINTS)
    total = sum((hi - lo).total_seconds() for lo, hi in bounds.values())
    width = BUCKET_SECONDS * max(1, math.ceil(total / max(1, points) / BUCKET_SECONDS))
    slices, index = [], {}
    if points:
        for rid, (lo, hi) in bounds.items():
            for i in range(math.ceil((hi - lo).total_seconds() / width)):
                index[(rid, i)] = len(slices)
                slices.append((rid, lo + timedelta(seconds=i * width)))
    return {"runs": runs, "bounds": bounds, "parameter_ids": pids, "width": width, "slices": slices,
            "index": index, "notes": notes}


def build_report(q: dict, plan: dict, rows: list, profiles: dict) -> dict:
    """rows: [{run_id, profile_revision_id, parameter_id, slice, synthetic, n, buckets, total, lo, hi}]."""
    pids, size = plan["parameter_ids"], len(plan["slices"])
    merged: dict = {}
    synthetic = False
    for r in rows:
        name, unit = profiles[r["profile_revision_id"]]["params"].get(r["parameter_id"], (None, None))
        m = merged.setdefault((r["parameter_id"], unit), {
            "n": 0, "total": 0.0, "lo": math.inf, "hi": -math.inf, "buckets": 0, "name": name,
            "sensor_kind": profiles[r["profile_revision_id"]]["sensor_kind"], "cells": {}})
        synthetic = synthetic or r["synthetic"]
        cells = [m]
        if size:
            cells.append(m["cells"].setdefault(plan["index"][(r["run_id"], r["slice"])],
                                               {"n": 0, "total": 0.0, "lo": math.inf, "hi": -math.inf}))
        for cell in cells:
            cell["n"] += r["n"]
            cell["total"] += r["total"]
            cell["lo"], cell["hi"] = min(cell["lo"], r["lo"]), max(cell["hi"], r["hi"])
        m["buckets"] += r["buckets"]
    parameters, constant = [], False
    for (pid, unit), m in sorted(merged.items(), key=lambda t: (pids.index(t[0][0]), t[0][1] or "")):
        out = {"parameter_id": pid, "name": m["name"], "unit": unit, "sensor_kind": m["sensor_kind"],
               "count": m["n"], "measured_seconds": m["buckets"] * BUCKET_SECONDS, "min": _number(m["lo"]),
               "max": _number(m["hi"]), "mean": _number(m["total"] / m["n"])}
        if size:
            if m["lo"] == m["hi"]:
                out["series"], constant = None, True
            else:
                got = [m["cells"].get(i) for i in range(size)]
                out["series"] = {
                    "mean": [None if g is None else _number(g["total"] / g["n"]) for g in got],
                    "min": [None if g is None else _number(g["lo"]) for g in got],
                    "max": [None if g is None else _number(g["hi"]) for g in got]}
        parameters.append(out)
    seen = {p["parameter_id"] for p in parameters}
    runs = []
    for rid, segs in plan["runs"].items():
        lo, hi = min(s["first"] for s in segs), max(s["last"] for s in segs)
        runs.append({"run_id": str(rid), "from": c.iso(lo), "to": c.iso(hi),
                     "seconds": round((hi - lo).total_seconds(), 1),
                     "segments": [{"segment_id": str(s["segment_id"]), "from": c.iso(s["first"]),
                                   "to": c.iso(s["last"]),
                                   "sensor_kind": profiles[s["profile_revision_id"]]["sensor_kind"],
                                   "parameter_ids": [p for p in pids
                                                     if p in profiles[s["profile_revision_id"]]["params"]]}
                                  for s in segs]})
    notes = list(plan["notes"])
    if constant:
        notes.append(NOTE_CONSTANT)
    if not q["include_synthetic"]:
        notes.append(c.NOTE_SYNTHETIC_EXCLUDED)
    units: dict = {}
    for p in parameters:
        units.setdefault(p["parameter_id"], []).append(p["unit"])
    order = [r["run_id"] for r in runs]
    return {"runs": runs, "slice_seconds": plan["width"] if size else None,
            "slices": [{"run": order.index(str(rid)), "from": c.iso(at)} for rid, at in plan["slices"]],
            "parameters": parameters, "no_values": [p for p in pids if p not in seen],
            "quality": {"contains_synthetic": synthetic,
                        "unit_conflicts": sorted(p for p, u in units.items() if len(u) > 1)},
            "notes": notes}


# ---- moments --------------------------------------------------------------------
def parse_moments(principal, args: dict, now: datetime) -> dict:
    q = _scope(principal, args, now)
    c.check_keys(args, {"vehicle_id", "run_ids", "from", "to", "conditions", "context_parameter_ids",
                        "around_seconds", "merge_gap_seconds", "limit", "include_synthetic"})
    raw = args.get("conditions")
    if not isinstance(raw, list) or not raw:
        raise c.invalid("conditions", "at least one condition required")
    if len(raw) > MAX_CONDITIONS:
        raise c.ReadError("limit_exceeded", "too many conditions", {"field": "conditions", "max": MAX_CONDITIONS})
    conditions = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"parameter_id", "op", "value"}:
            raise c.invalid("conditions", "each condition needs parameter_id, op and value")
        pid = c.parse_parameter_ids([item["parameter_id"]], "conditions", 1)[0]
        value = item["value"]
        if item["op"] not in OPS:
            raise c.invalid("conditions", "op must be <, <=, > or >=")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise c.invalid("conditions", "value must be a number")
        conditions.append((pid, item["op"], float(value)))
    context = c.parse_parameter_ids(args.get("context_parameter_ids"), "context_parameter_ids", 0)
    if len(context) > MAX_CONTEXT_IDS:
        raise c.ReadError("limit_exceeded", "too many context_parameter_ids",
                          {"field": "context_parameter_ids", "max": MAX_CONTEXT_IDS})
    around = args.get("around_seconds")
    q.update(conditions=conditions,
             parameter_ids=list(dict.fromkeys([p for p, _, _ in conditions] + context)),
             around=0.0 if around == 0 and not isinstance(around, bool) else c.parse_float(
                 around, "around_seconds", AROUND_DEFAULT, 0, AROUND_MAX),
             merge_gap=c.parse_float(args.get("merge_gap_seconds"), "merge_gap_seconds",
                                     MERGE_GAP_DEFAULT, 0, MERGE_GAP_MAX),
             limit=c.parse_int(args.get("limit"), "limit", MOMENTS_DEFAULT, 1, MOMENTS_MAX))
    # Conditions too: whether "latitude > x" matches already tells where the car was.
    c.check_position(principal, q["vehicle_id"], q["parameter_ids"])
    return q


def group_moments(q: dict, matches: list) -> list:
    """matches: [{run_id, profile_revision_id, captured_at}] in capture order -> moments with windows."""
    moments, current = [], {}
    gap = timedelta(seconds=q["merge_gap"])
    for m in matches:
        cur = current.get(m["run_id"])
        if cur is not None and m["captured_at"] - cur["last"] <= gap:
            cur["last"], cur["records"] = m["captured_at"], cur["records"] + 1
        else:
            cur = current[m["run_id"]] = {"run_id": m["run_id"], "first": m["captured_at"],
                                          "last": m["captured_at"], "records": 1}
            moments.append(cur)
    around = timedelta(seconds=q["around"])
    for m in moments:
        m["lo"] = m["first"] - around
        m["hi"] = min(m["last"], m["first"] + timedelta(seconds=CONTEXT_MAX_SECONDS)) + around
    return moments


def build_moments(q: dict, moments: list, next_from: datetime | None, context: list, profiles: dict) -> dict:
    """context: [{i, parameter_id, profile_revision_id, n, total, lo, hi}] for moments[i]."""
    if len(moments) > q["limit"]:
        next_from = moments[q["limit"]]["first"]
        moments = moments[:q["limit"]]
    values: dict = {}
    conflicts = set()
    for r in context:
        if r["i"] >= len(moments):
            continue
        unit = profiles[r["profile_revision_id"]]["params"][r["parameter_id"]][1]
        cell = values.setdefault(r["i"], {}).setdefault(
            r["parameter_id"], {"unit": unit, "n": 0, "total": 0.0, "lo": math.inf, "hi": -math.inf})
        if cell["unit"] != unit:
            conflicts.add(r["parameter_id"])
            continue
        cell["n"] += r["n"]
        cell["total"] += r["total"]
        cell["lo"], cell["hi"] = min(cell["lo"], r["lo"]), max(cell["hi"], r["hi"])
    out, long = [], False
    for i, m in enumerate(moments):
        long = long or (m["last"] - m["first"]).total_seconds() > CONTEXT_MAX_SECONDS
        got = values.get(i, {})
        out.append({"run_id": str(m["run_id"]), "from": c.iso(m["first"]), "to": c.iso(m["last"]),
                    "seconds": round((m["last"] - m["first"]).total_seconds(), 3), "records": m["records"],
                    "values": {p: None if p not in got else {
                        "min": _number(got[p]["lo"]), "max": _number(got[p]["hi"]),
                        "mean": _number(got[p]["total"] / got[p]["n"]), "unit": got[p]["unit"]}
                        for p in q["parameter_ids"]}})
    notes = []
    if len(q["conditions"]) > 1:
        notes.append(NOTE_NOT_TOGETHER)
    if long:
        notes.append(NOTE_CONTEXT)
    if not q["include_synthetic"]:
        notes.append(c.NOTE_SYNTHETIC_EXCLUDED)
    return {"moments": out, "returned": len(out), "truncated": next_from is not None,
            "next_from": c.iso(next_from), "around_seconds": q["around"],
            "quality": {"unit_conflicts": sorted(conflicts)}, "notes": notes}
