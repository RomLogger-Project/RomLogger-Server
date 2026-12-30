"""PostgreSQL implementation of the read functions (contract §3, read_model_v1 §8).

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
from . import analysis as a
from . import drive_checks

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

# The same from the ten-second summaries kept by ingest (store._update_buckets), for the part of
# the scope made of whole ten seconds. Reading the records of a long run hit the time limit.
_STATS_BUCKETS = """SELECT parameter_id, profile_revision_id, sum(n)::bigint AS n, min(lo) AS lo,
    max(hi) AS hi, sum(total) AS total, min(first_at) AS first, max(last_at) AS last,
    bool_or(synthetic) AS synth_seen
  FROM v1_value_buckets
  WHERE vehicle_id=%(v)s AND parameter_id = ANY(%(pids)s::text[]) AND (%(synth)s OR NOT synthetic)
    AND (profile_revision_id = ANY(%(real)s::uuid[]) AND NOT synthetic
         OR profile_revision_id = ANY(%(syn)s::uuid[]) AND synthetic)
    AND (cardinality(%(runs)s::uuid[])=0 OR run_id = ANY(%(runs)s::uuid[]))
    AND (cardinality(%(segs)s::uuid[])=0 OR segment_id = ANY(%(segs)s::uuid[]))
    AND (%(from)s::timestamptz IS NULL OR bucket_start >= %(from)s::timestamptz)
    AND (%(to)s::timestamptz IS NULL OR bucket_start < %(to)s::timestamptz)
  GROUP BY parameter_id, profile_revision_id"""

# Latest observation per parameter by capture time; ingest_seq breaks ties so a
# late-arriving *older* capture never replaces a newer one. ``v1_latest_values`` is kept by
# ingest (store._update_latest). Searching the records instead reads all of them for an item
# without a recent value, which hit the time limit at ~300k records.
_LATEST = f"""SELECT DISTINCT ON (l.parameter_id) l.parameter_id AS pid, {_ROW_COLS}, v.value
  FROM v1_latest_values l
  JOIN v1_records r ON r.record_id=l.record_id
  JOIN v1_values v ON v.record_id=l.record_id AND v.parameter_id=l.parameter_id
  WHERE l.vehicle_id=%(v)s AND l.parameter_id = ANY(%(pids)s::text[]) AND (%(synth)s OR NOT l.synthetic)
  ORDER BY l.parameter_id, l.captured_at DESC, l.ingest_seq DESC"""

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

# Observations are counted in v1_segment_summary, which ingest keeps up to date: the records of the
# vehicle are not read. The summary knows nothing about the snapshot of a cursor, so the runs that
# received something since then (%(grown)s) are counted from their records (_GROWN_RUNS).
_GROWN_RUNS = f"""UNION ALL
    SELECT r.run_id, r.segment_id, min(r.captured_at), max(r.captured_at), count(*)
    FROM v1_records r WHERE {_OBS} AND r.run_id = ANY(%(grown)s::uuid[]) AND r.ingest_seq <= %(snap)s
    GROUP BY 1,2"""
_RUNS = """WITH seg AS (
    SELECT run_id, segment_id, first_at, last_at, n FROM v1_segment_summary
    WHERE vehicle_id=%(v)s AND (%(synth)s OR source_kind<>'synthetic') AND run_id <> ALL(%(grown)s::uuid[])
    {grown}), agg AS (
    SELECT run_id, min(first_at) AS first, max(last_at) AS last, sum(n)::bigint AS n,
      array_agg(DISTINCT segment_id) AS segments FROM seg GROUP BY run_id)
  SELECT a.run_id, a.first, a.last, a.n, a.segments, ru.device_id FROM agg a JOIN v1_runs ru USING (run_id)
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
            # effective_io_concurrency: the default (1) waits for one page at a time, which is slow
            # when the records are not in memory. The Web Console reads the same way.
            db.execute("SELECT set_config('statement_timeout', %s, true),"
                       " set_config('effective_io_concurrency', '100', true)",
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


def _latest(db, vid, pids, synth) -> dict:
    if not pids:
        return {}
    return {r["pid"]: r for r in db.execute(_LATEST, {"pids": pids, "v": vid, "synth": synth})}


# ---- contract §3 --------------------------------------------------------------
def list_vehicles(principal, **args):
    c.require_reader(principal)
    c.check_keys(args, set())
    if not principal.vehicle_ids:
        return {"vehicles": []}
    with _read() as db:
        rows = db.execute("""SELECT v.vehicle_id, v.display_name,
              (SELECT max(s.last_received) FROM v1_segment_summary s WHERE s.vehicle_id=v.vehicle_id
                 AND s.source_kind<>'synthetic') AS last_received_at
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
        c.check_position(principal, vid, pids)
        now = db.execute("SELECT now() AS now").fetchone()["now"]
        base = {"v": vid, "synth": synth}
        if not pids:
            seen = [r["parameter_id"] for r in db.execute(
                _AUTO_PIDS, {**base, "scan": c.STATUS_AUTO_SCAN_ROWS, "lim": c.MAX_PARAMETER_IDS + 1})]
            seen = c.shown(principal, vid, seen)
            if len(seen) > c.MAX_PARAMETER_IDS:
                notes.append(c.NOTE_PARAMETERS_TRUNCATED)
            pids = seen[:c.MAX_PARAMETER_IDS]
        profiles = _profiles(db, vid)
        hits = _latest(db, vid, pids, synth)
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
        pids = c.shown(principal, vid, sorted({pid for p in profiles.values() for pid in p["params"]}))
        last = {pid: h["captured_at"] for pid, h in _latest(db, vid, pids, synth).items()}
        caps = {r["parameter_id"]: r["availability"] for r in db.execute(
            """SELECT parameter_id, availability FROM v1_capability_parameters
               WHERE snapshot_id=%s""", (store.current_capability_snapshot(db, vid),))}
    return c.parameter_list(
        [(prid, p["created_at"], p["sensor_kind"],
          [(pid, *p["params"][pid]) for pid in c.shown(principal, vid, p["params"])])
         for prid, p in profiles.items()], last, caps)


def list_measurement_runs(principal, **args):
    q = c.parse_runs_args(principal, args, lambda p, raw: c.authorize_vehicle(p, raw))
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        snapshot, after = _page_start(db, principal, q, "runs")
        grown = [r["run_id"] for r in db.execute(
            """SELECT DISTINCT run_id FROM v1_records WHERE vehicle_id=%s AND ingest_seq > %s
               AND kind='observation'""", (q["vehicle_id"], snapshot))] if after else []
        rows = db.execute(_RUNS.format(grown=_GROWN_RUNS if grown else ""), {
            "v": q["vehicle_id"], "synth": q["include_synthetic"],
            "snap": snapshot, "grown": grown, "from": q["from"], "to": q["to"],
            "ak": after[0] if after else None, "ar": after[1] if after else None,
            "lim": q["limit"] + 1}).fetchall()
        page, more = rows[:q["limit"]], len(rows) > q["limit"]
        profiles = _profiles(db, q["vehicle_id"])
        segs: dict = {}
        if page:
            # Only segments with observations visible under include_synthetic
            # (a synthetic segment of a mixed run is hidden by default).
            for s in db.execute("""SELECT segment_id, run_id, profile_revision_id FROM v1_segments
                    WHERE segment_id = ANY(%s::uuid[]) ORDER BY segment_id""",
                                ([x for r in page for x in r["segments"]],)):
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
        for part, (sql, scope) in enumerate(_stats_parts(q, prids, profiles) if prids else ()):
            for r in db.execute(sql, scope):
                synthetic = synthetic or r["synth_seen"]
                groups[(r["parameter_id"], (r["profile_revision_id"], part))] = _group(
                    r, _unit(profiles, r["profile_revision_id"], r["parameter_id"]))
    return c.stats_result(q["parameter_ids"], groups, synthetic)


def _stats_parts(q: dict, prids: list, profiles: dict):
    """Whole ten seconds from the summaries, the cut ends of the range from the records."""
    raw = {**_scope_params(q, prids), "pids": q["parameter_ids"]}
    step, tick = timedelta(seconds=a.BUCKET_SECONDS), timedelta(microseconds=1)
    start, end = q["from"], q["to"]
    lo = hi = None
    if start is not None:
        lo = a.floor_bucket(start)
        lo = lo if lo == start else lo + step
    if end is not None:
        hi = a.floor_bucket(end)      # ``to`` is inclusive: its own ten seconds are never whole
    if start is not None and end is not None and lo >= hi:
        return [(_STATS, raw)]

    def wanted(prid, synthetic):
        kind = profiles[prid]["sensor_kind"]
        source = "synthetic" if synthetic else "ecu" if kind == "ecu" else "device_sensor"
        return ((not q["sensor_kinds"] or kind in q["sensor_kinds"])
                and (not q["source_kinds"] or source in q["source_kinds"]))
    parts = [(_STATS_BUCKETS, {**raw, "from": lo, "to": hi, "real": [p for p in prids if wanted(p, False)],
                               "syn": [p for p in prids if wanted(p, True)]})]
    if start is not None and lo != start:
        parts.append((_STATS, {**raw, "to": lo - tick}))
    if end is not None:
        parts.append((_STATS, {**raw, "from": hi}))
    return parts


# ---- whole-drive analysis (analysis.py) ------------------------------------------
_BUCKET_SCOPE = """b.vehicle_id=%(v)s AND (%(synth)s OR NOT b.synthetic)
    AND (cardinality(%(runs)s::uuid[])=0 OR b.run_id = ANY(%(runs)s::uuid[]))
    AND (%(from)s::timestamptz IS NULL OR b.bucket_start >= %(from)s::timestamptz)
    AND (%(to)s::timestamptz IS NULL OR b.bucket_start < %(to)s::timestamptz)"""

_SPANS = f"""SELECT b.run_id, b.segment_id, b.profile_revision_id, min(b.first_at) AS first,
    max(b.last_at) AS last FROM v1_value_buckets b WHERE {_BUCKET_SCOPE} GROUP BY 1,2,3"""

_REPORT = f"""SELECT b.run_id, b.profile_revision_id, b.parameter_id, b.synthetic,
    floor(extract(epoch FROM b.bucket_start - o.lo) / %(width)s)::int AS slice,
    sum(b.n)::bigint AS n, count(DISTINCT b.bucket_start) AS buckets, sum(b.total) AS total,
    min(b.lo) AS lo, max(b.hi) AS hi
  FROM v1_value_buckets b
  JOIN unnest(%(orun)s::uuid[], %(olo)s::timestamptz[]) AS o(run_id, lo) ON o.run_id=b.run_id
  WHERE {_BUCKET_SCOPE} AND b.parameter_id = ANY(%(pids)s::text[]) GROUP BY 1,2,3,4,5"""

# The values of record ``r`` come from the received record itself, not from v1_values: its rows are
# spread over the whole table, so many records meant reading most of it from disk. Ingest writes
# both from the same list.
_RECORD_VALUES = "jsonb_to_recordset(r.payload->'values') AS v(parameter_id text, value float8)"

# One index range per moment. OFFSET 0 keeps PostgreSQL from turning it into a join over all records
# of the vehicle: it cannot estimate BETWEEN with bounds that come from another row.
_CONTEXT = f"""SELECT w.i, v.parameter_id, r.profile_revision_id, count(*) AS n, sum(v.value) AS total,
    min(v.value) AS lo, max(v.value) AS hi
  FROM unnest(%(i)s::int[], %(wrun)s::uuid[], %(wlo)s::timestamptz[], %(whi)s::timestamptz[])
    AS w(i, run_id, lo, hi)
  CROSS JOIN LATERAL (SELECT r.payload, r.profile_revision_id FROM v1_records r
    WHERE r.vehicle_id=%(v)s AND r.captured_at BETWEEN w.lo AND w.hi AND r.run_id=w.run_id
      AND r.kind='observation' AND (%(synth)s OR r.source_kind<>'synthetic') OFFSET 0) r
  CROSS JOIN LATERAL {_RECORD_VALUES}
  WHERE v.parameter_id = ANY(%(pids)s::text[])
  GROUP BY 1,2,3"""


def _analysis_scope(db, q: dict) -> dict:
    p = {"v": q["vehicle_id"], "synth": q["include_synthetic"], "runs": q["run_ids"],
         "from": None if q["from"] is None else a.floor_bucket(q["from"]), "to": q["to"]}
    if q["newest"]:
        row = db.execute(f"""SELECT b.run_id FROM v1_value_buckets b WHERE {_BUCKET_SCOPE}
            ORDER BY b.bucket_start DESC, b.last_at DESC, b.run_id DESC LIMIT 1""", p).fetchone()
        p["runs"] = [row["run_id"]] if row else [q["vehicle_id"]]   # no data: matches no run
    return p


_CHECK_RUN = """SELECT run_id, synthetic, min(first_at) AS first, max(last_at) AS last FROM v1_value_buckets
  WHERE vehicle_id=%(v)s AND (%(synth)s OR NOT synthetic) AND run_id = COALESCE(%(run)s::uuid, (
    SELECT run_id FROM v1_value_buckets WHERE vehicle_id=%(v)s AND (%(synth)s OR NOT synthetic)
    ORDER BY bucket_start DESC, last_at DESC, run_id DESC LIMIT 1))
  GROUP BY 1, 2 ORDER BY synthetic LIMIT 1"""


def check_drive(principal, **args):
    q = a.parse_check(principal, args)
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        run = db.execute(_CHECK_RUN, {"v": q["vehicle_id"], "run": q["run_id"],
                                      "synth": q["include_synthetic"]}).fetchone()
        result = run and drive_checks.check_run(db, q["vehicle_id"], run["run_id"], _profiles(db, q["vehicle_id"]),
                                                run["synthetic"])
    return a.build_check(run, result)


def get_drive_report(principal, **args):
    q = a.parse_report(principal, args, _now())
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        profiles = _profiles(db, q["vehicle_id"])
        scope = _analysis_scope(db, q)
        plan = a.plan_report(q, db.execute(_SPANS, scope).fetchall(), profiles)
        rows = db.execute(_REPORT, {**scope, "pids": plan["parameter_ids"], "width": plan["width"],
                                    "orun": list(plan["bounds"]),
                                    "olo": [lo for lo, _ in plan["bounds"].values()]}).fetchall()
    return a.build_report(q, plan, rows, profiles)


def find_moments(principal, **args):
    q = a.parse_moments(principal, args, _now())
    ops = [(f"c{i}", a.OPS[op]) for i, (_, op, _) in enumerate(q["conditions"])]
    params = {f"c{i}p": pid for i, (pid, _, _) in enumerate(q["conditions"])}
    params |= {f"c{i}v": value for i, (_, _, value) in enumerate(q["conditions"])}
    # A ten-second summary can only contain a match if its minimum/maximum satisfies the condition.
    possible = [f"(b.parameter_id=%({k}p)s AND b.{'lo' if op[0] == '<' else 'hi'} {op} %({k}v)s)" for k, op in ops]
    candidates = f"""SELECT b.segment_id, b.bucket_start FROM v1_value_buckets b
        WHERE {_BUCKET_SCOPE} AND ({' OR '.join(possible)})
        GROUP BY b.segment_id, b.bucket_start, b.synthetic
        HAVING {' AND '.join(f'bool_or({p})' for p in possible)}
        ORDER BY b.bucket_start, b.segment_id LIMIT {a.MAX_CANDIDATE_BUCKETS + 1}"""
    met = " AND ".join(f"bool_or(v.parameter_id=%({k}p)s AND v.value {op} %({k}v)s)" for k, op in ops)
    matching = f"""SELECT r.run_id, r.captured_at FROM (SELECT DISTINCT * FROM
          unnest(%(segs)s::uuid[], %(starts)s::timestamptz[]) AS u(segment_id, lo)) w
        CROSS JOIN LATERAL (SELECT r.record_id, r.run_id, r.captured_at, r.payload FROM v1_records r
          WHERE r.vehicle_id=%(v)s AND r.captured_at >= w.lo
            AND r.captured_at < w.lo + interval '{a.BUCKET_SECONDS} seconds' AND r.segment_id=w.segment_id
            AND r.kind='observation' AND (%(synth)s OR r.source_kind<>'synthetic')
            AND (%(xfrom)s::timestamptz IS NULL OR r.captured_at >= %(xfrom)s::timestamptz)
            AND (%(to)s::timestamptz IS NULL OR r.captured_at < %(to)s::timestamptz) OFFSET 0) r
        WHERE (SELECT {met} FROM {_RECORD_VALUES})
        ORDER BY r.captured_at, r.record_id"""
    with _read() as db:
        _vehicle(db, principal, args.get("vehicle_id"))
        profiles = _profiles(db, q["vehicle_id"])
        params |= _analysis_scope(db, q) | {"xfrom": q["from"]}
        found = db.execute(candidates, params).fetchall()
        next_from = None
        if len(found) > a.MAX_CANDIDATE_BUCKETS:
            next_from = found[-1]["bucket_start"]
            found = [f for f in found if f["bucket_start"] < next_from]
        moments = a.group_moments(q, db.execute(matching, {
            **params, "segs": [f["segment_id"] for f in found],
            "starts": [f["bucket_start"] for f in found]}).fetchall())
        shown = moments[:q["limit"]]
        context = db.execute(_CONTEXT, {
            "v": q["vehicle_id"], "synth": q["include_synthetic"], "pids": q["parameter_ids"],
            "i": list(range(len(shown))), "wrun": [m["run_id"] for m in shown],
            "wlo": [m["lo"] for m in shown], "whi": [m["hi"] for m in shown]}).fetchall()
    return a.build_moments(q, moments, next_from, context, profiles)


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
