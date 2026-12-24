"""PostgreSQL implementation of the six read functions (contract §3).

- Fixed SQL with parameter binding only; no caller-supplied SQL fragments.
- Each call runs in one REPEATABLE READ, READ ONLY transaction with a 5 s
  ``statement_timeout`` (SET LOCAL via set_config), so all queries of a call
  see one consistent snapshot and cannot write.
- Vehicle scope is checked from the Principal before any query and the
  vehicle must exist; both failures give the same ``not_found``.
- Paging snapshots are ``v1_ingest_clock.last_seq`` (ingest serializes per
  vehicle and commits records and clock together), so rows that arrive later
  never enter pages of an existing cursor.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import psycopg

from .. import store
from . import _common as c

_OBS = "r.vehicle_id=%(v)s AND r.kind='observation' AND (%(synth)s OR r.source_kind<>'synthetic')"

_SCOPE = _OBS + """
  AND r.profile_revision_id = ANY(%(prids)s::uuid[])
  AND (cardinality(%(runs)s::uuid[])=0 OR r.run_id = ANY(%(runs)s::uuid[]))
  AND (cardinality(%(segs)s::uuid[])=0 OR r.segment_id = ANY(%(segs)s::uuid[]))
  AND (%(from)s::timestamptz IS NULL OR r.captured_at >= %(from)s::timestamptz)
  AND (%(to)s::timestamptz IS NULL OR r.captured_at <= %(to)s::timestamptz)
  AND (cardinality(%(src)s::text[])=0 OR r.source_kind = ANY(%(src)s::text[]))
  AND (cardinality(%(sen)s::text[])=0 OR COALESCE(r.sensor_kind,'ecu') = ANY(%(sen)s::text[]))
"""

_ROW_COLS = """r.record_id, r.captured_at, r.received_at, r.run_id, r.segment_id,
  r.profile_revision_id, r.sequence, r.source_kind, COALESCE(r.sensor_kind,'ecu') AS sensor_kind"""

_QUERY_PAGE = {
    "asc": f"""SELECT {_ROW_COLS} FROM v1_records r WHERE {_SCOPE}
      AND r.ingest_seq <= %(snap)s
      AND (%(ak)s::timestamptz IS NULL OR (r.captured_at, r.record_id) > (%(ak)s::timestamptz, %(ar)s::uuid))
      ORDER BY r.captured_at ASC, r.record_id ASC LIMIT %(lim)s""",
    "desc": f"""SELECT {_ROW_COLS} FROM v1_records r WHERE {_SCOPE}
      AND r.ingest_seq <= %(snap)s
      AND (%(ak)s::timestamptz IS NULL OR (r.captured_at, r.record_id) < (%(ak)s::timestamptz, %(ar)s::uuid))
      ORDER BY r.captured_at DESC, r.record_id DESC LIMIT %(lim)s""",
}

_STATS = f"""SELECT v.parameter_id, r.profile_revision_id, count(*) AS n, min(v.value) AS lo,
    max(v.value) AS hi, sum(v.value) AS total, min(r.captured_at) AS first,
    max(r.captured_at) AS last, bool_or(r.source_kind='synthetic') AS synth_seen
  FROM v1_records r JOIN v1_values v
    ON v.record_id=r.record_id AND v.parameter_id = ANY(%(pids)s::text[])
  WHERE {_SCOPE}
  GROUP BY v.parameter_id, r.profile_revision_id"""

# Latest observation per parameter by capture time; ingest_seq breaks ties so a
# late-arriving *older* capture never replaces a newer one.
# Ingest accepts a value only if its profile revision declares the parameter, so only
# those revisions are searched (index v1_records_profile_time). Walking all records of
# the vehicle instead reads every one of them for an item without a value (timeout at
# ~300k records). EXISTS drops declared items that never had a value.
_LATEST = f"""SELECT DISTINCT ON (p.pid) p.pid, x.*
  FROM unnest(%(pids)s::text[], %(prids)s::uuid[]) AS p(pid, prid)
  CROSS JOIN LATERAL (
    SELECT {_ROW_COLS}, r.ingest_seq, v.value FROM v1_records r
    JOIN v1_values v ON v.record_id=r.record_id AND v.parameter_id=p.pid
    WHERE {_OBS} AND r.profile_revision_id=p.prid
    ORDER BY r.captured_at DESC, r.ingest_seq DESC LIMIT 1) x
  WHERE EXISTS (SELECT 1 FROM v1_values e WHERE e.parameter_id=p.pid)
  ORDER BY p.pid, x.captured_at DESC, x.ingest_seq DESC"""

_AUTO_PIDS = f"""SELECT DISTINCT v.parameter_id FROM (
    SELECT r.record_id FROM v1_records r WHERE {_OBS}
    ORDER BY r.captured_at DESC, r.ingest_seq DESC LIMIT %(scan)s) x
  JOIN v1_values v ON v.record_id=x.record_id ORDER BY 1 LIMIT %(lim)s"""

_WINDOW = f"""SELECT v.parameter_id, r.profile_revision_id, count(*) AS n, min(v.value) AS lo,
    max(v.value) AS hi, sum(v.value) AS total, min(r.captured_at) AS first,
    max(r.captured_at) AS last
  FROM v1_records r JOIN v1_values v
    ON v.record_id=r.record_id AND v.parameter_id = ANY(%(pids)s::text[])
  WHERE {_OBS} AND r.captured_at >= %(since)s
  GROUP BY v.parameter_id, r.profile_revision_id"""

_RUNS = f"""WITH agg AS (
    SELECT r.run_id, min(r.captured_at) AS first, max(r.captured_at) AS last, count(*) AS n
    FROM v1_records r WHERE {_OBS} AND r.ingest_seq <= %(snap)s GROUP BY r.run_id)
  SELECT a.run_id, a.first, a.last, a.n, ru.device_id FROM agg a JOIN v1_runs ru USING (run_id)
  WHERE (%(from)s::timestamptz IS NULL OR a.last >= %(from)s::timestamptz)
    AND (%(to)s::timestamptz IS NULL OR a.first <= %(to)s::timestamptz)
    AND (%(ak)s::timestamptz IS NULL OR (a.last, a.run_id) < (%(ak)s::timestamptz, %(ar)s::uuid))
  ORDER BY a.last DESC, a.run_id DESC LIMIT %(lim)s"""


def _now() -> datetime:
    # Clock for resolving default query windows before any DB access.
    return datetime.now(timezone.utc)


def _connect():
    try:
        return store.connect()
    except KeyError:   # DATABASE_URL not configured
        raise c.ReadError("unavailable", "telemetry store is unavailable") from None
    except psycopg.Error:
        raise c.ReadError("unavailable", "telemetry store is unavailable") from None


@contextmanager
def _read():
    """One read-only, consistent, time-bounded transaction; DB faults -> safe errors.

    Every psycopg error is mapped to a fixed message: raw server messages can
    contain SQL fragments or values and are never passed through.
    """
    conn = _connect()
    try:
        with conn as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            db.execute("SELECT set_config('statement_timeout', %s, true)",
                       (str(c.STATEMENT_TIMEOUT_MS),))
            yield db
    except psycopg.errors.QueryCanceled:
        raise c.ReadError("timeout", "query exceeded the time limit; narrow the scope") from None
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        raise c.ReadError("unavailable", "read model schema is not available") from None
    except psycopg.Error:
        raise c.ReadError("unavailable", "telemetry store is unavailable") from None


def _vehicle(db, principal, raw):
    vid = c.authorize_vehicle(principal, raw)
    if db.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s", (vid,)).fetchone() is None:
        raise c.ReadError("not_found", "vehicle not found")
    return vid


def _profiles(db, vid) -> dict:
    out = {}
    for row in db.execute("""SELECT profile_revision_id, created_at, payload
            FROM v1_profile_revisions WHERE vehicle_id=%s""", (vid,)):
        payload = row["payload"]
        out[row["profile_revision_id"]] = {
            "created_at": row["created_at"],
            "sensor_kind": payload.get("sensor_kind") or "ecu",
            "params": {p["parameter_id"]: (p.get("name"), p.get("unit"))
                       for p in payload.get("parameters", [])}}
    return out


def _unit(profiles, prid, pid):
    p = profiles.get(prid)
    hit = p["params"].get(pid) if p else None
    return hit[1] if hit else None


def _snapshot(db, vid) -> int:
    row = db.execute("SELECT last_seq FROM v1_ingest_clock WHERE vehicle_id=%s", (vid,)).fetchone()
    return row["last_seq"] if row else 0


def _group(row, unit) -> dict:
    return {"unit": unit, "profile_revision_id": row["profile_revision_id"], "count": row["n"],
            "min": row["lo"], "max": row["hi"], "sum": row["total"], "first": row["first"],
            "last": row["last"]}


def _latest(db, vid, profiles, pids, synth) -> dict:
    """Newest observation of each parameter; ``profiles`` are the vehicle's (``_profiles``)."""
    wanted = set(pids)
    pairs = [(pid, prid) for prid, p in profiles.items() for pid in p["params"] if pid in wanted]
    if not pairs:
        return {}
    return {r["pid"]: r for r in db.execute(_LATEST, {
        "pids": [pid for pid, _ in pairs], "prids": [prid for _, prid in pairs],
        "v": vid, "synth": synth})}


# ---- contract §3 --------------------------------------------------------------
def list_vehicles(principal, **args):
    c.require_reader(principal)
    c.check_keys(args, set())
    if not principal.vehicle_ids:
        return {"vehicles": []}
    with _read() as db:
        rows = db.execute("""SELECT v.vehicle_id, v.display_name,
              (SELECT r.received_at FROM v1_records r WHERE r.vehicle_id=v.vehicle_id
                 AND r.kind='observation' AND r.source_kind<>'synthetic'
               ORDER BY r.ingest_seq DESC LIMIT 1) AS last_received_at
            FROM v1_vehicles v WHERE v.vehicle_id = ANY(%s::uuid[])
            ORDER BY v.vehicle_id""", (sorted(principal.vehicle_ids, key=str),)).fetchall()
    return {"vehicles": [{"vehicle_id": str(r["vehicle_id"]), "display_name": r["display_name"],
                          "last_received_at": c.iso(r["last_received_at"])} for r in rows]}


def get_vehicle_status(principal, **args):
    c.authorize_vehicle(principal, args.get("vehicle_id"))
    c.check_keys(args, {"vehicle_id", "parameter_ids", "window_seconds", "include_synthetic",
                        "stale_after_seconds"})
    pids = c.parse_parameter_ids(args.get("parameter_ids"), "parameter_ids", 0)
    window = c.parse_int(args.get("window_seconds"), "window_seconds", 60, 1, c.STATUS_WINDOW_MAX)
    synth = c.parse_bool(args.get("include_synthetic"), "include_synthetic")
    stale_after = c.parse_float(args.get("stale_after_seconds"), "stale_after_seconds",
                                c.STALE_AFTER_DEFAULT, 0, c.STALE_AFTER_MAX)
    notes = [c.NOTE_SEPARATE_OBSERVATIONS]
    if not synth:
        notes.append(c.NOTE_SYNTHETIC_EXCLUDED)
    with _read() as db:
        vid = _vehicle(db, principal, args.get("vehicle_id"))
        now = db.execute("SELECT now() AS now").fetchone()["now"]
        base = {"v": vid, "synth": synth}
        if not pids:
            seen = [r["parameter_id"] for r in db.execute(
                _AUTO_PIDS, {**base, "scan": c.STATUS_AUTO_SCAN_ROWS, "lim": c.MAX_PARAMETER_IDS + 1})]
            if len(seen) > c.MAX_PARAMETER_IDS:
                notes.append(c.NOTE_PARAMETERS_TRUNCATED)
            pids = seen[:c.MAX_PARAMETER_IDS]
        profiles = _profiles(db, vid)
        hits = _latest(db, vid, profiles, pids, synth)
        groups: dict = {}
        if pids:
            for r in db.execute(_WINDOW, {**base, "pids": pids,
                                          "since": now - timedelta(seconds=window)}):
                groups.setdefault(r["parameter_id"], []).append(
                    _group(r, _unit(profiles, r["profile_revision_id"], r["parameter_id"])))
        dev = db.execute("""SELECT device_id, reported_at, received_at, state FROM v1_device_status
              WHERE vehicle_id=%s ORDER BY reported_at DESC, device_id LIMIT 1""", (vid,)).fetchone()
    latest = {}
    for pid in pids:
        h = hits.get(pid)
        latest[pid] = c.latest_cell(
            None if h is None else {**h, "unit": _unit(profiles, h["profile_revision_id"], pid)},
            now, stale_after)
    if any(cell["future_timestamp"] for cell in latest.values()):
        notes.append(c.NOTE_FUTURE_TIMESTAMP)
    stats = {pid: c.window_stat(pid, groups.get(pid, []), notes) for pid in pids}
    device = None if dev is None else {
        "device_id": str(dev["device_id"]), "reported_at": c.iso(dev["reported_at"]),
        "received_at": c.iso(dev["received_at"]), "state": c.safe_status(dev["state"])}
    return {"vehicle_id": str(vid), "server_time": c.iso(now), "device": device,
            "latest": latest, "window_stats": stats, "notes": notes}


def list_parameters(principal, **args):
    c.authorize_vehicle(principal, args.get("vehicle_id"))
    c.check_keys(args, {"vehicle_id", "sensor_kind", "include_synthetic"})
    kind = c.parse_sensor_kind(args.get("sensor_kind"))
    synth = c.parse_bool(args.get("include_synthetic"), "include_synthetic")
    with _read() as db:
        vid = _vehicle(db, principal, args.get("vehicle_id"))
        profiles = {k: p for k, p in _profiles(db, vid).items()
                    if kind is None or p["sensor_kind"] == kind}
        pids = sorted({pid for p in profiles.values() for pid in p["params"]})
        last = {pid: h["captured_at"] for pid, h in _latest(db, vid, profiles, pids, synth).items()}
        caps = {r["parameter_id"]: r["availability"] for r in db.execute(
            """SELECT parameter_id, availability FROM v1_capability_parameters
               WHERE snapshot_id=%s""", (store.current_capability_snapshot(db, vid),))}
    return c.parameter_list(
        [(prid, p["created_at"], p["sensor_kind"],
          [(pid, nm, un) for pid, (nm, un) in p["params"].items()])
         for prid, p in profiles.items()], last, caps)


def list_measurement_runs(principal, **args):
    q = c.parse_runs_args(principal, args, lambda p, raw: c.authorize_vehicle(p, raw))
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        snapshot, after = _page_start(db, principal, q, "runs")
        rows = db.execute(_RUNS, {"v": q["vehicle_id"], "synth": q["include_synthetic"],
                                  "snap": snapshot, "from": q["from"], "to": q["to"],
                                  "ak": after[0] if after else None,
                                  "ar": after[1] if after else None,
                                  "lim": q["limit"] + 1}).fetchall()
        page, more = rows[:q["limit"]], len(rows) > q["limit"]
        profiles = _profiles(db, q["vehicle_id"])
        segs: dict = {}
        if page:
            # Only segments with observations visible under include_synthetic
            # (a synthetic segment of a mixed run is hidden by default).
            for s in db.execute("""SELECT s.segment_id, s.run_id, s.profile_revision_id
                    FROM v1_segments s WHERE s.run_id = ANY(%(runs)s::uuid[]) AND EXISTS (
                      SELECT 1 FROM v1_records r WHERE r.run_id=s.run_id
                        AND r.segment_id=s.segment_id AND r.kind='observation'
                        AND (%(synth)s OR r.source_kind<>'synthetic') AND r.ingest_seq <= %(snap)s)
                    ORDER BY s.segment_id""",
                                {"runs": [r["run_id"] for r in page],
                                 "synth": q["include_synthetic"], "snap": snapshot}):
                prof = profiles.get(s["profile_revision_id"])
                segs.setdefault(s["run_id"], []).append({
                    "segment_id": str(s["segment_id"]),
                    "profile_revision_id": None if s["profile_revision_id"] is None
                    else str(s["profile_revision_id"]),
                    "sensor_kind": prof["sensor_kind"] if prof else None})
    runs = [{"run_id": str(r["run_id"]), "device_id": str(r["device_id"]),
             "first_captured_at": c.iso(r["first"]), "last_captured_at": c.iso(r["last"]),
             "observation_count": r["n"], "segments": segs.get(r["run_id"], [])} for r in page]
    nxt = None
    if more:
        nxt = c.sign_cursor(principal, c.query_fingerprint("runs", q), snapshot,
                            [c.iso(page[-1]["last"]), str(page[-1]["run_id"])])
    return {"runs": runs, "next_cursor": nxt}


def query_telemetry(principal, **args):
    q = c.parse_query_args(principal, args, for_stats=False, now=_now())
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        snapshot, after = _page_start(db, principal, q, "query")
        profiles = _profiles(db, q["vehicle_id"])
        prids = [k for k, p in profiles.items() if any(x in p["params"] for x in q["parameter_ids"])]
        recs = []
        if prids:
            recs = db.execute(_QUERY_PAGE[q["direction"]], {
                **_scope_params(q, prids), "snap": snapshot,
                "ak": c.parse_time(after[0], "cursor") if after else None,
                "ar": after[1] if after else None, "lim": q["limit"] + 1}).fetchall()
        values: dict = {}
        if recs:
            for v in db.execute("""SELECT record_id, parameter_id, value FROM v1_values
                    WHERE record_id = ANY(%s::uuid[]) AND parameter_id = ANY(%s::text[])""",
                                ([r["record_id"] for r in recs], q["parameter_ids"])):
                values.setdefault(v["record_id"], {})[v["parameter_id"]] = v["value"]
    builder = c.QueryPageBuilder(q)
    for r in recs:
        units = {pid: _unit(profiles, r["profile_revision_id"], pid) for pid in q["parameter_ids"]}
        declared = {pid for pid in q["parameter_ids"]
                    if pid in profiles[r["profile_revision_id"]]["params"]}
        if not builder.add({**r, "values": values.get(r["record_id"], {}),
                            "declared": declared, "units": units}):
            break
    fp = c.query_fingerprint("query", q)
    return builder.finish(principal, snapshot, lambda last: c.sign_cursor(
        principal, fp, snapshot, last, bounds=c.cursor_bounds(q)))


def get_telemetry_stats(principal, **args):
    q = c.parse_query_args(principal, args, for_stats=True, now=_now())
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        profiles = _profiles(db, q["vehicle_id"])
        prids = [k for k, p in profiles.items() if any(x in p["params"] for x in q["parameter_ids"])]
        groups, synthetic = {}, False
        if prids:
            for r in db.execute(_STATS, {**_scope_params(q, prids), "pids": q["parameter_ids"]}):
                synthetic = synthetic or r["synth_seen"]
                groups[(r["parameter_id"], r["profile_revision_id"])] = _group(
                    r, _unit(profiles, r["profile_revision_id"], r["parameter_id"]))
    return c.stats_result(q["parameter_ids"], groups, synthetic)


# ---- internals ----------------------------------------------------------------
def _scope_params(q: dict, prids: list) -> dict:
    return {"v": q["vehicle_id"], "synth": q["include_synthetic"], "prids": prids,
            "runs": q["run_ids"], "segs": q["segment_ids"], "from": q["from"], "to": q["to"],
            "src": q["source_kinds"], "sen": q["sensor_kinds"]}


def _page_start(db, principal, q: dict, kind: str):
    if q.get("cursor") is None:
        return _snapshot(db, q["vehicle_id"]), None
    snapshot, last, bounds = c.open_cursor(principal, q["cursor"], c.query_fingerprint(kind, q))
    c.apply_cursor_bounds(q, bounds)
    return snapshot, last
