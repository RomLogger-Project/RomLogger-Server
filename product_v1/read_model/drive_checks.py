"""Drive checks: which measured values of one run were outside published reference values.

No AI and no learned model: fixed rules, the same answer for the same recording. The rules, their
sources and the wording of the result are in docs/interfaces/drive_checks_v1.md.

This file exists twice, byte for byte: ``product_v1/read_model/drive_checks.py`` (MCP) and
``webconsole/backend/romlogger_web/drive_checks.py`` (Web Console, a separate image and database
role). tests/test_product_v1_drive_checks.py fails when they differ. Standard library only.

The ten-second summaries (``v1_value_buckets``) decide what is clearly inside or outside; the
records are read only for the ten-second steps in which it is not clear.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

STEP = timedelta(seconds=10)              # one row of v1_value_buckets
MAX_STEPS_READ = 180                      # ten-second steps whose records are read per call
MERGE_SECONDS = 2.0                       # outside readings closer than this are one episode
MAX_EPISODES = 10                         # listed per check; the count covers all
MIN_SPAN_SECONDS, MIN_READINGS = 10, 3    # less than this is not judged
IAM_STEP = 0.05                           # smaller changes of the learned value are not a fall
KNOCK_BEFORE_FALL = 60                    # s; knock this close to a fall belongs to it
KNOCK_REPEATS, KNOCK_DEEP = 3, 2.0        # episodes, multiple of the limit
FULL_THROTTLE, FULL_THROTTLE_SETTLE = 90.0, 1.0


@dataclass(frozen=True)
class Check:
    key: str
    names: tuple                          # name patterns, best first
    limits: dict                          # unit (lower case) -> (lo, hi); "" = any unit
    possible: tuple                       # outside this the reading itself is wrong
    condition: str = "always"
    attention_seconds: float = 5.0        # outside for this long -> attention, shorter -> note


CHECKS = (
    Check("iam", (r"^IAM\b", r"ignition advance multiplier"), {"": (1.0, None)}, (0, 1.001)),
    Check("knock", (r"^feedback knock correction", r"^knock correction\*?$"), {"": (-2.8, None)}, (-40, 40)),
    Check("fine_knock", (r"^fine learning knock correction",), {"": (-2.8, None)}, (-40, 40)),
    Check("af_correction", (r"^A/F Correction #1\b",), {"%": (-20, 20)}, (-99, 99)),
    Check("af_learning", (r"^A/F Learning #1(?! [A-D]\b)",), {"%": (-10, 10)}, (-99, 99)),
    Check("coolant", (r"^coolant temp",), {"c": (None, 102), "f": (None, 215)}, (-39, 400)),
    Check("boost_error", (r"^boost error",), {"kpa": (-10.3, 10.3), "psi": (-1.5, 1.5), "bar": (-0.103, 0.103)},
          (-300, 300), "full_throttle", FULL_THROTTLE_SETTLE),
)
# Read together with the checks: the driving condition, the evidence chart, and wrong readings.
CONTEXT = {
    "rpm": ((r"^engine speed",), (0, 12000)),
    "throttle": ((r"^throttle opening",), (0, 100.5)),
    "pedal": ((r"^accelerator pedal",), (0, 100.5)),
    "boost": ((r"^manifold relative pressure",), (-300, 500)),
    "battery": ((r"^battery voltage",), (0, 20.3)),
    # Not judged. A reply that was not read correctly (0xFF: 215 C, 255 km/h) shows in these two,
    # while the same reply gives values that look possible elsewhere, e.g. a throttle of 100 %.
    "intake_temp": ((r"^intake air temperature",), (-39, 400)),
    "speed": ((r"^vehicle speed",), (0, 254)),
}
_BY_UNIT = {("coolant", "c"): (-39, 150), ("intake_temp", "c"): (-39, 150), ("speed", "mph"): (0, 158)}


def _rank(patterns, name) -> int | None:
    return next((i for i, p in enumerate(patterns) if re.search(p, name or "", re.I)), None)


def resolve(profiles: dict) -> dict:
    """parameter_id -> role, from the names in the profile revisions."""
    roles: dict = {}
    for p in profiles.values():
        if p["sensor_kind"] != "ecu":
            continue
        for pid, (name, _unit) in p["params"].items():
            for key, patterns in [(ch.key, ch.names) for ch in CHECKS] + [(k, v[0]) for k, v in CONTEXT.items()]:
                rank = _rank(patterns, name)
                if rank is not None:
                    roles[pid] = (key, rank)
                    break
    return roles


# ---- database -------------------------------------------------------------------
CELLS_SQL = """SELECT segment_id, profile_revision_id, parameter_id, bucket_start, n, lo, hi, first_at, last_at
  FROM v1_value_buckets WHERE segment_id IN (SELECT segment_id FROM v1_segments WHERE run_id=%(run)s)
    AND synthetic=%(synth)s AND parameter_id = ANY(%(pids)s::text[])
  ORDER BY bucket_start, segment_id, parameter_id"""

# One index range per step; OFFSET 0 keeps PostgreSQL from reading every record of the vehicle instead.
# The values come from the received record itself: the rows of v1_values are spread over the whole
# table, so a long drive meant reading much of it from disk. Ingest writes both from the same list.
# One row per record: with one row per value, handing over the rows took longer than reading them.
RAW_SQL = """SELECT r.segment_id, r.captured_at, v.pids, v.numbers
  FROM (SELECT DISTINCT * FROM unnest(%(segs)s::uuid[], %(starts)s::timestamptz[]) AS u(segment_id, lo)) w
  CROSS JOIN LATERAL (SELECT r.record_id, r.segment_id, r.captured_at, r.payload FROM v1_records r
    WHERE r.vehicle_id=%(v)s AND r.captured_at >= w.lo AND r.captured_at < w.lo + interval '10 seconds'
      AND r.segment_id=w.segment_id AND r.kind='observation'
      AND (r.source_kind='synthetic')=%(synth)s OFFSET 0) r
  CROSS JOIN LATERAL (SELECT array_agg(v.parameter_id) AS pids, array_agg(v.value) AS numbers
    FROM jsonb_to_recordset(r.payload->'values') AS v(parameter_id text, value float8)
    WHERE v.parameter_id = ANY(%(pids)s::text[]) AND v.value IS NOT NULL) v
  WHERE v.pids IS NOT NULL
  ORDER BY r.captured_at, r.record_id"""


def check_run(db, vehicle_id, run_id, profiles: dict, synthetic: bool = False) -> dict:
    """``db``: a connection whose rows are dicts. Reads only."""
    pids = sorted(resolve(profiles))
    # For this transaction only: compiling RAW_SQL (JIT) takes longer than it saves.
    db.execute("SELECT set_config('jit', 'off', true)")
    cells = db.execute(CELLS_SQL, {"run": run_id, "synth": synthetic, "pids": pids}).fetchall()

    def read(steps):
        rows = db.execute(RAW_SQL, {"v": vehicle_id, "synth": synthetic, "pids": pids,
                                    "segs": [s for s, _ in steps], "starts": [t for _, t in steps]}).fetchall()
        return [(r["captured_at"], r["segment_id"], dict(zip(r["pids"], r["numbers"]))) for r in rows]
    return evaluate(profiles, cells, read)


# ---- rules (pure) -----------------------------------------------------------------
def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _num(x):
    if x is None:
        return None
    x = float(f"{x:.5g}")
    return int(x) if x == int(x) else x


def _seconds(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds()


def _outside(value: float, limit: tuple) -> bool:
    return (limit[0] is not None and value < limit[0]) or (limit[1] is not None and value > limit[1])


def _excess(value: float, limit: tuple) -> float:
    return max(limit[0] - value if limit[0] is not None else 0, value - limit[1] if limit[1] is not None else 0, 0)


def _possible(role: str, unit: str | None) -> tuple:
    by_unit = _BY_UNIT.get((role, (unit or "").lower().lstrip("°")))
    return by_unit or next((ch.possible for ch in CHECKS if ch.key == role), None) or CONTEXT[role][1]


def _pick(cells: list, roles: dict, profiles: dict) -> dict:
    """role -> its cells, one parameter per segment and one unit for the whole run."""
    best: dict = {}
    for x in cells:
        role, rank = roles[x["parameter_id"]]
        at = (role, x["segment_id"])
        best[at] = min(best.get(at, (99, "")), (rank, x["parameter_id"]))
    out: dict = {}
    for x in cells:
        role, _ = roles[x["parameter_id"]]
        if best[(role, x["segment_id"])][1] == x["parameter_id"]:
            name, unit = profiles[x["profile_revision_id"]]["params"].get(x["parameter_id"], (None, None))
            out.setdefault(role, []).append({**x, "name": name, "unit": unit})
    for role, own in out.items():
        units: dict = {}
        for x in own:
            units[x["unit"]] = units.get(x["unit"], 0) + x["n"]
        unit = max(units, key=lambda u: (units[u], u or ""))
        out[role] = [x for x in own if x["unit"] == unit]
    return out


def _limit(check: Check, unit: str | None):
    return check.limits.get("") or check.limits.get((unit or "").lower().lstrip("°"))


def _wrong(x: dict, possible: tuple) -> bool:
    return x["lo"] < possible[0] or x["hi"] > possible[1]


def _steps_to_read(chosen: dict) -> tuple[list, bool]:
    """The ten-second steps whose summary does not settle the question, most important first."""
    wanted: dict = {}

    def want(x, priority, excess=0.0):
        key = (x["segment_id"], x["bucket_start"])
        wanted[key] = min(wanted.get(key, (99, 0.0)), (priority, -excess))
    full = {(x["segment_id"], x["bucket_start"]) for role in ("throttle", "pedal")
            for x in chosen.get(role, []) if x["hi"] >= FULL_THROTTLE}
    for role, own in chosen.items():
        check = next((ch for ch in CHECKS if ch.key == role), None)
        limit = _limit(check, own[0]["unit"]) if check else None
        for x in own:
            if _wrong(x, _possible(role, x["unit"])):
                want(x, 3)
            if limit is None:
                continue
            if role == "iam":
                if x["lo"] != x["hi"]:
                    want(x, 0, x["hi"] - x["lo"])
            elif check.condition == "full_throttle":
                if (x["segment_id"], x["bucket_start"]) in full:
                    want(x, 1)
            elif _outside(x["lo"], limit) != _outside(x["hi"], limit) or (
                    _outside(x["lo"], limit) and (x["lo"] < 0) != (x["hi"] < 0)):
                want(x, 2 if role in ("knock", "fine_knock") else 4,
                     max(_excess(x["lo"], limit), _excess(x["hi"], limit)))
    order = sorted(wanted, key=lambda k: (*wanted[k], k[1], str(k[0])))
    return sorted(order[:MAX_STEPS_READ], key=lambda k: (k[1], str(k[0]))), len(order) > MAX_STEPS_READ


def _step(at: datetime) -> datetime:
    return datetime.fromtimestamp(at.timestamp() // 10 * 10, timezone.utc)


def _intervals(cells: list) -> dict:
    """bucket_start -> usual seconds between two readings of the item in the segment(s) of that step.

    Per segment, not per run: the device reads slowly changing items less often when many items are
    measured, and the items can be changed during a run."""
    gaps: dict = {}
    for x in cells:
        gaps.setdefault(x["segment_id"], []).extend(
            [_seconds(x["first_at"], x["last_at"]) / (x["n"] - 1)] if x["n"] > 1 else [])
    usual = {s: sorted(g)[len(g) // 2] if g else 10.0 for s, g in gaps.items()}
    out: dict = {}
    for x in cells:
        out[x["bucket_start"]] = max(out.get(x["bucket_start"], 0.0), usual[x["segment_id"]])
    return out


def _episodes(items: list, limit: tuple, intervals: dict) -> list:
    """items: (start, end, lo, hi, n) in time order -> episodes outside the limit."""
    out, broken = [], True
    for start, end, lo, hi, n in items:
        if not (_outside(lo, limit) or _outside(hi, limit)):
            broken = True
            continue
        worst = lo if _excess(lo, limit) >= _excess(hi, limit) else hi
        gap = _seconds(out[-1]["to"], start) if out else math.inf
        usual = max(intervals.get(_step(t), 0.0) for t in (out[-1]["to"], start)) if MERGE_SECONDS < gap < math.inf else 0.0
        if gap <= (MERGE_SECONDS if broken else max(MERGE_SECONDS, 3 * usual)):
            e = out[-1]
            e["to"], e["readings"] = max(e["to"], end), e["readings"] + n
            if _excess(worst, limit) > _excess(e["worst"], limit):
                e["worst"] = worst
        else:
            out.append({"from": start, "to": end, "worst": worst, "readings": n})
        broken = False
    return out


def _falls(items: list) -> list:
    """Downward steps of a learned value: (time, before, after). Steps in a row are one fall."""
    out, previous = [], None
    points = [p for start, end, lo, hi, _ in items for p in ([(start, hi), (end, lo)] if lo != hi else [(start, lo)])]
    for at, value in points:
        if previous is not None and value <= previous - IAM_STEP:
            if out and _seconds(out[-1][0], at) <= MERGE_SECONDS and out[-1][2] == previous:
                out[-1] = (out[-1][0], out[-1][1], value)
            else:
                out.append((at, previous, value))
        previous = value
    return out


def _full_throttle_items(records: list, pid_of: dict) -> list:
    """Boost error readings taken at full throttle, after the pressure had time to build up."""
    out, since, last = [], None, None
    for at, segment, values in records:
        load = [values[p] for role in ("throttle", "pedal")
                if (p := pid_of.get((role, segment))) is not None and p in values]
        if not load:
            continue
        if max(load) < FULL_THROTTLE:
            since = None
            continue
        if since is None or _seconds(last, at) > MERGE_SECONDS:
            since = at
        last = at
        x = values.get(pid_of.get(("boost_error", segment)))
        if x is not None and _seconds(since, at) >= FULL_THROTTLE_SETTLE:
            out.append((at, at, x, x, 1))
    return out


def _level(check: Check, limit: tuple, episodes: list, falls: list) -> str:
    if not episodes:
        return "ok"
    if check.key == "iam":
        return "attention"
    if check.key in ("knock", "fine_knock"):
        deep = any(e["worst"] <= limit[0] * KNOCK_DEEP for e in episodes)
        before = any(0 <= _seconds(e["from"], at) <= KNOCK_BEFORE_FALL for e in episodes for at, _, _ in falls)
        return "attention" if deep or before or len(episodes) >= KNOCK_REPEATS else "note"
    longest = max(_seconds(e["from"], e["to"]) for e in episodes)
    return "attention" if longest >= check.attention_seconds else "note"


def evaluate(profiles: dict, cells: list, read_raw) -> dict:
    """cells: rows of CELLS_SQL; read_raw([(segment_id, bucket_start)]) -> the records of those steps
    in time order: (captured_at, segment_id, {parameter_id: value})."""
    roles = resolve(profiles)
    chosen = _pick(cells, roles, profiles)
    pid_of = {(role, x["segment_id"]): x["parameter_id"] for role, own in chosen.items() for x in own}
    role_of = {pid: role for (role, _), pid in pid_of.items()}
    unit_of = {x["parameter_id"]: x["unit"] for own in chosen.values() for x in own}
    name_of = {x["parameter_id"]: x["name"] for own in chosen.values() for x in own}
    steps, truncated = _steps_to_read(chosen)

    # One impossible value means the reply of the ECU was not read correctly: the other values of
    # the same record are not used for judging either. Nothing is deleted.
    possible = {p: _possible(role, unit_of[p]) for p, role in role_of.items()}
    records, wrong = [], {}
    for at, segment, values in read_raw(steps) if steps else ():
        bad = [p for p, x in values.items() if p in possible and not possible[p][0] <= x <= possible[p][1]]
        for p in bad:
            w = wrong.setdefault(p, {"readings": 0, "from": at, "to": at, "example": values[p]})
            w["readings"], w["to"] = w["readings"] + 1, at
        if not bad:
            records.append((at, segment, values))
    judged = {p for p, role in role_of.items() if role not in CONTEXT}
    in_step: dict = {}
    key = own = None
    for at, segment, values in records:                # in time order: look the step up only when it changes
        if (now := (segment, _step(at))) != key:
            key, own = now, in_step.setdefault(now, {})
        for p in judged & values.keys():
            own.setdefault(p, []).append((at, at, values[p], values[p], 1))

    read = set(steps)
    items: dict = {}
    for role, own in chosen.items():
        if role in CONTEXT:
            continue
        out = items[role] = []
        for x in own:
            key = (x["segment_id"], x["bucket_start"])
            if key in read:
                out += in_step.get(key, {}).get(x["parameter_id"], [])
            elif not _wrong(x, _possible(role, x["unit"])):
                out.append((x["first_at"], x["last_at"], x["lo"], x["hi"], x["n"]))
        out.sort(key=lambda i: i[0])
    falls = _falls(items.get("iam", []))

    checks, skipped, detail = [], [], {}
    for check in CHECKS:
        own = chosen.get(check.key)
        if not own:
            skipped.append({"check": check.key, "reason": "not_measured"})
            continue
        limit = _limit(check, own[0]["unit"])
        got = items[check.key]
        if limit is None:
            skipped.append({"check": check.key, "reason": "unknown_unit"})
            continue
        if sum(i[4] for i in got) * 2 < sum(x["n"] for x in own):
            skipped.append({"check": check.key, "reason": "unusable_readings"})
            continue
        if check.condition == "full_throttle":
            if not any(role in chosen for role in ("throttle", "pedal")):
                skipped.append({"check": check.key, "reason": "no_throttle"})
                continue
            got = _full_throttle_items(records, pid_of)
            if not got:
                skipped.append({"check": check.key, "reason": "no_full_throttle"})
                continue
        # Summaries that were not read (limit reached) may be only partly outside: one instant each.
        shown = [(s, s, lo, hi, n) if lo != hi and _outside(lo, limit) != _outside(hi, limit) else (s, e, lo, hi, n)
                 for s, e, lo, hi, n in got]
        episodes = _episodes(shown, limit, _intervals(own))
        if not episodes and check.condition == "always" and (
                _seconds(got[0][0], max(i[1] for i in got)) < MIN_SPAN_SECONDS
                or sum(i[4] for i in got) < MIN_READINGS):
            skipped.append({"check": check.key, "reason": "too_short"})
            continue
        level = _level(check, limit, episodes, falls)
        pids = sorted({x["parameter_id"] for x in own})
        worst = sorted(episodes, key=lambda e: -_excess(e["worst"], limit))[:MAX_EPISODES]
        out = {"check": check.key, "level": level, "parameter_ids": pids, "name": own[0]["name"],
               "unit": own[0]["unit"], "limit": {"min": _num(limit[0]), "max": _num(limit[1])},
               "condition": check.condition, "readings": sum(i[4] for i in got),
               "min": _num(min(i[2] for i in got)), "max": _num(max(i[3] for i in got)),
               "episode_count": len(episodes),
               "longest_seconds": round(max((_seconds(e["from"], e["to"]) for e in episodes), default=0), 1),
               "episodes": [{"from": _iso(e["from"]), "to": _iso(e["to"]), "worst": _num(e["worst"])}
                            for e in sorted(worst, key=lambda e: e["from"])]}
        if check.key == "iam":
            out["last"] = _num(got[-1][2])
        checks.append(out)
        detail[check.key] = {"episodes": episodes, "limit": limit, "level": level, "first": got[0][0],
                             "last": max(i[1] for i in got)}

    return {"findings": _findings(checks, detail, falls, pid_of), "checks": checks, "not_judged": skipped,
            "wrong_readings": [{"parameter_id": p, "name": name_of[p], "unit": unit_of[p],
                                "readings": w["readings"], "from": _iso(w["from"]), "to": _iso(w["to"]),
                                "example": _num(w["example"])} for p, w in sorted(wrong.items())],
            "parameters": {pid: role for (role, _), pid in sorted(pid_of.items(), key=lambda kv: kv[1])},
            "truncated": truncated}


def _findings(checks: list, detail: dict, falls: list, pid_of: dict) -> list:
    out, used = [], set()
    any_pid = {role: pid for (role, _), pid in sorted(pid_of.items(), key=lambda kv: str(kv[0][1]))}

    def chart(main: list, start: datetime, end: datetime) -> dict:
        pids = [any_pid[r] for r in dict.fromkeys([*main, "knock", "boost", "rpm", "throttle"]) if r in any_pid]
        return {"from": _iso(start), "to": _iso(end), "parameter_ids": pids[:4]}
    by_key = {ch["check"]: ch for ch in checks}
    if by_key.get("iam", {}).get("level") == "attention":
        iam, d = by_key["iam"], detail["iam"]
        finding = {"check": "iam", "kind": "low", "from": iam["episodes"][0]["from"], "to": iam["episodes"][-1]["to"],
                   "worst": iam["min"], "last": iam["last"], "limit": iam["limit"], "unit": iam["unit"],
                   "recovered": iam["last"] >= d["limit"][0], "related": []}
        window = (d["first"], d["last"])
        if falls:
            at, before, after = max(falls, key=lambda f: f[1] - f[2])
            finding.update(kind="fell", fall={"at": _iso(at), "before": _num(before), "after": _num(after)},
                           **{"from": _iso(at)})
            start = at - timedelta(seconds=10)
            for key in ("knock", "fine_knock"):
                near = [e for e in detail.get(key, {}).get("episodes", [])
                        if 0 <= _seconds(e["from"], at) <= KNOCK_BEFORE_FALL]
                if near:
                    limit = detail[key]["limit"]
                    finding["related"].append({
                        "check": key, "from": _iso(near[0]["from"]), "to": _iso(near[-1]["to"]), "count": len(near),
                        "worst": _num(max(near, key=lambda e: _excess(e["worst"], limit))["worst"]),
                        "limit": by_key[key]["limit"], "unit": by_key[key]["unit"]})
                    start = min(start, near[0]["from"])
                    if all(abs(_seconds(e["from"], at)) <= KNOCK_BEFORE_FALL for e in detail[key]["episodes"]):
                        used.add(key)             # the same incident: nothing to report on its own
            window = (start - timedelta(seconds=5), at + timedelta(seconds=30))
        finding["evidence"] = chart(["iam"], *window)
        out.append(finding)
    for ch in checks:
        if ch["level"] != "attention" or ch["check"] == "iam" or ch["check"] in used:
            continue
        d = detail[ch["check"]]
        worst = max(d["episodes"], key=lambda e: (_excess(e["worst"], d["limit"]), _seconds(e["from"], e["to"])))
        end = min(worst["to"], worst["from"] + timedelta(seconds=120))
        out.append({"check": ch["check"], "kind": "outside", "from": _iso(worst["from"]), "to": _iso(worst["to"]),
                    "worst": _num(worst["worst"]), "limit": ch["limit"], "unit": ch["unit"],
                    "episode_count": ch["episode_count"], "longest_seconds": ch["longest_seconds"], "related": [],
                    "evidence": chart([ch["check"]], worst["from"] - timedelta(seconds=15),
                                      end + timedelta(seconds=15))})
    return out
