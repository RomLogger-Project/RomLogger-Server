"""API behaviour on the synthetic scenario (tools/synthdb.py)."""
import csv
import io
from datetime import datetime, timedelta, timezone
from uuid import UUID

import psycopg
import pytest
from psycopg.rows import dict_row

from authutil import logged_in, make_settings
from romlogger_web.app import create_app
from romlogger_web.db import Database
from romlogger_web.queries import logs
from romlogger_web.queries.logs import calendar
from romlogger_web.queries.trips import gnss_points


def runs_of(client, va, **params):
    r = client.get(f"/api/vehicles/{va}/runs", params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


@pytest.fixture(scope="module")
def run_ids(client, va):
    items = runs_of(client, va)
    by = {}
    for x in items:
        if x["gap_records"] and x["data_class"] == "real_only" and not x["spans_midnight"]:
            by["gap"] = x["run_id"]
        if x["data_class"] == "mixed":
            by["mixed"] = x["run_id"]
        if x["spans_midnight"]:
            by["midnight"] = x["run_id"]
        if x["data_class"] == "synthetic_only" and x["gnss_observations"]:
            by["synthetic"] = x["run_id"]
        if x["data_class"] == "synthetic_only" and not x["gnss_observations"]:
            by["synthetic_nognss"] = x["run_id"]
        if x["data_class"] == "real_only" and x["overlaps_with"]:
            by["overlap_real"] = x["run_id"]
    assert set(by) == {"gap", "midnight", "synthetic", "synthetic_nognss", "overlap_real", "mixed"}
    return by


def test_vehicles_hide_token(client):
    r = client.get("/api/vehicles")
    assert r.status_code == 200
    assert "token" not in r.text
    names = [v["display_name"] for v in r.json()["items"]]
    assert names == ["合成車両A（架空）", "合成車両B（架空）"]
    revoked = [d for v in r.json()["items"] for d in v["devices"] if d["revoked"]]
    assert len(revoked) == 1 and revoked[0]["display_name"] is None
    assert all(d["display_name"] == "Test phone" for v in r.json()["items"] for d in v["devices"] if not d["revoked"])


def test_overview(client, va):
    o = client.get(f"/api/vehicles/{va}/overview").json()
    assert o["runs"] == 6
    assert o["real_observations"] > 0 and o["synthetic_observations"] > 0
    kinds = {(x["sensor_kind"], x["data"]) for x in o["latest"]}
    assert ("ecu", "real") in kinds and ("ecu", "synthetic") in kinds and ("gnss", "real") in kinds
    p25 = next(p for p in o["parameters"] if p["parameter_id"] == "P25")
    assert p25["unit_conflict"] and set(p25["units_seen"]) == {"kPa", "psi"}
    assert next(p for p in o["parameters"] if p["parameter_id"] == "P8")["capability"] == "verified_readable"


def test_overview_latest_is_the_newest_record_of_each_class(client, owner, va):
    want = {}
    for sensor, synthetic, at, received in owner.execute(
            """SELECT DISTINCT ON (1, 2) COALESCE(sensor_kind,'ecu'), source_kind='synthetic', captured_at, received_at
               FROM v1_records WHERE vehicle_id=%s AND kind='observation'
               ORDER BY 1, 2, captured_at DESC, received_at DESC""", (va,)):
        want[sensor, "synthetic" if synthetic else "real"] = (at, received)
    got = {(x["sensor_kind"], x["data"]): (datetime.fromisoformat(x["last_captured_at"]),
                                           datetime.fromisoformat(x["last_received_at"]))
           for x in client.get(f"/api/vehicles/{va}/overview").json()["latest"]}
    newest = {s: max(at for (k, _), (at, _) in want.items() if k == s) for s, _ in want}
    assert got == {k: v for k, v in want.items() if v[0] >= newest[k[0]] - timedelta(days=7)}


def test_run_markers_match_the_records(owner, va):
    """Runs whose +-1 day spans overlap: each marker is counted once, for its own run only."""
    with owner.transaction():
        cur = owner.cursor(row_factory=dict_row)
        ids = [r["run_id"] for r in cur.execute("SELECT run_id FROM v1_runs WHERE vehicle_id=%s", (va,)).fetchall()]
        rows = logs.run_aggregates(cur, va, ids)
        assert cur.execute("SHOW enable_indexscan").fetchone()["enable_indexscan"] == "on"
        assert len(rows) == len(ids) and any(r["gaps"] for r in rows) and any(r["events"] for r in rows)
        for r in rows:
            want = cur.execute(
                """WITH o AS (SELECT min(captured_at) AS lo, max(captured_at) AS hi FROM v1_records
                              WHERE run_id=%(r)s AND kind='observation')
                   SELECT count(*) FILTER (WHERE kind='gap') AS gaps, count(*) FILTER (WHERE kind='event') AS events,
                          min(captured_at) AS first, max(captured_at) AS last,
                          array_agg(DISTINCT source_kind ORDER BY source_kind) AS sources
                   FROM v1_records, o WHERE run_id=%(r)s
                     AND captured_at BETWEEN o.lo - interval '1 day' AND o.hi + interval '1 day'""",
                {"r": r["run_id"]}).fetchone()
            assert {k: r[k] for k in want} == want


def test_reads_do_not_use_jit(pg):
    db = Database(make_settings(pg["web_url"]))
    try:
        with db.read() as conn:
            assert conn.execute("SHOW jit").fetchone()["jit"] == "off"
    finally:
        db.close()


def test_readers_leave_the_planner_setting_as_it_was(owner, va):
    lo, hi = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc)
    with owner.transaction():
        cur = owner.cursor(row_factory=dict_row)
        assert calendar(cur, va, "Asia/Tokyo", lo, hi)
        items = logs.runs(cur, va, lo, hi, "all", "Asia/Tokyo", 200, 0)["items"]
        assert items and logs.run_detail(cur, va, UUID(items[0]["run_id"]), "Asia/Tokyo")
        assert logs.markers(cur, va, lo=lo, hi=hi) and gnss_points(cur, va, lo, hi, "real", None, 100000)
        assert cur.execute("SHOW enable_indexscan").fetchone()["enable_indexscan"] == "on"


def test_calendar_classes_tokyo(client, va):
    days = {d["date"]: d for d in client.get(f"/api/vehicles/{va}/calendar", params={"month": "2026-12"}).json()["days"]}
    assert set(days) == {"2026-12-10", "2026-12-11", "2026-12-12", "2026-12-15", "2026-12-16"}
    assert days["2026-12-10"]["data_class"] == "real_only" and days["2026-12-10"]["runs"] == 2
    assert days["2026-12-11"]["runs"] == 1          # midnight run continues on the 11th
    assert days["2026-12-12"]["data_class"] == "mixed"
    assert days["2026-12-15"]["data_class"] == "synthetic_only"
    assert days["2026-12-10"]["gap_records"] == 1
    assert days["2026-12-16"]["data_class"] == "mixed"
    # agent gaps take their run's class (Android wire: event/gap are always source_kind=agent)
    assert days["2026-12-12"]["synthetic_gap_records"] == 1
    assert days["2026-12-16"]["unknown_class_gap_records"] == 1
    assert days["2026-12-10"]["synthetic_gap_records"] == 0


def test_calendar_utc_shifts_days(client, va):
    days = {d["date"] for d in client.get(f"/api/vehicles/{va}/calendar",
                                          params={"month": "2026-12", "tz": "UTC"}).json()["days"]}
    # 2026-12-10 09:00 JST = 12-10 00:00 UTC; 12-15 08:00 JST = 12-14 23:00 UTC
    assert "2026-12-14" in days and "2026-12-11" not in days


def test_runs_flags_and_filters(client, va, run_ids):
    allr = {x["run_id"]: x for x in runs_of(client, va, from_date="2026-12-11", to_date="2026-12-11")}
    assert run_ids["midnight"] in allr          # appears on its end day too
    m = allr[run_ids["midnight"]]
    assert m["local_start_date"] == "2026-12-10" and m["local_end_date"] == "2026-12-11"
    real = {x["run_id"] for x in runs_of(client, va, data="real")}
    assert run_ids["synthetic"] not in real and run_ids["gap"] in real
    synth = {x["run_id"] for x in runs_of(client, va, data="synthetic")}
    assert synth == {run_ids["synthetic"], run_ids["synthetic_nognss"], run_ids["mixed"]}
    detail = client.get(f"/api/vehicles/{va}/runs/{run_ids['overlap_real']}").json()
    assert detail["overlaps_with"] == [run_ids["synthetic"]]
    assert detail["real_overlaps_with"] == []   # the other run holds synthetic data only
    assert {s["sensor_kind"] for s in detail["segments"]} == {"ecu", "gnss"}


def test_empty_day(client, va):
    assert runs_of(client, va, from_date="2026-12-01", to_date="2026-12-09") == []


@pytest.mark.parametrize("path,params,status", [
    ("/api/vehicles/not-a-uuid/runs", {}, 422),
    ("/api/vehicles/00000000-0000-0000-0000-000000000000/runs", {}, 404),
    ("/api/vehicles/{va}/calendar", {"month": "2026-13"}, 422),
    ("/api/vehicles/{va}/calendar", {"month": "2026-12", "tz": "Mars/Base"}, 422),
    ("/api/vehicles/{va}/runs", {"from_date": "2026-01-01", "to_date": "2026-12-31"}, 422),
    ("/api/vehicles/{va}/runs", {"from_date": "2026-12-10"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "P8"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "P8;DROP", "from": "2026-12-10T00:00:00Z",
                                   "to": "2026-12-10T01:00:00Z"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": ",".join(f"P{i}" for i in range(9)),
                                   "from": "2026-12-10T00:00:00Z", "to": "2026-12-10T01:00:00Z"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "P8", "from": "2026-12-01T00:00:00Z",
                                   "to": "2026-12-10T01:00:00Z"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "P8", "from": "2026-12-10T00:00:00",
                                   "to": "2026-12-10T01:00:00"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "P8", "data": "all", "from": "2026-12-10T00:00:00Z",
                                   "to": "2026-12-10T01:00:00Z"}, 422),
    ("/api/vehicles/{va}/series", {"parameter_ids": "gnss.latitude", "from": "2026-12-10T00:00:00Z",
                                   "to": "2026-12-10T01:00:00Z"}, 422),
    ("/api/vehicles/{va}/trips", {}, 422),
    ("/api/vehicles/{va}/export.csv", {}, 422),
    ("/api/vehicles/{va}/export.csv", {"from_date": "2026-10-01", "to_date": "2026-12-31"}, 422),
    ("/api/nope", {}, 404),
])
def test_invalid_inputs(client, va, path, params, status):
    r = client.get(path.format(va=va), params=params)
    assert r.status_code == status, r.text


def test_cross_vehicle_run_is_not_found(client, vb, run_ids):
    for path in (f"/api/vehicles/{vb}/runs/{run_ids['gap']}",
                 f"/api/vehicles/{vb}/series?parameter_ids=P8&run_id={run_ids['gap']}",
                 f"/api/vehicles/{vb}/trips?run_id={run_ids['gap']}",
                 f"/api/vehicles/{vb}/export.csv?run_id={run_ids['gap']}"):
        assert client.get(path).status_code == 404, path


def test_series_missing_breaks_and_stats(client, va, run_ids):
    r = client.get(f"/api/vehicles/{va}/series", params={
        "run_id": run_ids["gap"], "parameter_ids": "P8,P58,gnss.speed,NOPE", "max_points": 4000})
    s = {x["parameter_id"]: x for x in r.json()["series"]}
    assert s["P58"]["stats"]["missing_count"] == 720            # omitted, never 0
    assert s["P58"]["stats"]["min"] > 0.5
    assert s["P8"]["downsampled"] is True and s["P8"]["raw_count"] == 7200
    assert s["gnss.speed"]["downsampled"] is False and None in s["gnss.speed"]["points"]  # 60 s gap
    assert s["NOPE"]["missing_reason"] == "not_defined"
    assert [m["event_type"] for m in r.json()["markers"]] == ["logger_started", "gnss_unavailable"]
    pts = [p for p in s["P8"]["points"] if p]
    assert all(a[0] <= b[0] for a, b in zip(pts, pts[1:]))


def test_series_together_equals_one_by_one_without_more_queries(pg, va, monkeypatch):
    p = {"from": "2026-12-10T00:00:00Z", "to": "2026-12-12T12:00:00Z", "max_points": 1000}
    pids = ["P8", "P58", "gnss.speed", "P25", "NOPE"]           # P25: two units, two revisions
    calls = []
    execute = psycopg.Connection.execute

    def counted(self, query, *a, **kw):
        calls.append(query)
        return execute(self, query, *a, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", counted)

    db = Database(make_settings(pg["web_url"], series_max_span_hours=72))
    with logged_in(create_app(db.settings, db), "owner") as c:
        def get(ids):
            calls.clear()
            r = c.get(f"/api/vehicles/{va}/series", params={**p, "parameter_ids": ",".join(ids)})
            assert r.status_code == 200, r.text
            return r.json(), sum("v1_records r" in q for q in calls)

        together, queries = get(pids)
        alone = [get([x]) for x in pids]
    db.close()
    assert queries <= max(n for _, n in alone)                  # the cost of one parameter
    key = ("parameter_id", "unit", "name", "raw_count", "downsampled", "stats", "missing_reason")
    single = [s for r, _ in alone for s in r["series"]]
    for a, b in zip(together["series"], single, strict=True):
        for st in filter(None, (a["stats"], b["stats"])):
            st["mean"] = round(st["mean"], 6)                   # the order of a float sum varies
        assert [a[k] for k in key] == [b[k] for k in key]
    raw = {s["parameter_id"]: s["points"] for s in together["series"] if not s["downsampled"]}
    assert all(raw[s["parameter_id"]] == s["points"] for s in single
               if s["parameter_id"] in raw and not s["downsampled"])
    assert together["notes"] == ["unit_conflict:P25"]


def test_series_never_mixes_real_and_synthetic(client, va, run_ids):
    p = {"run_id": run_ids["synthetic"], "parameter_ids": "P8"}
    real = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "real"}).json()["series"][0]
    syn = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "synthetic"}).json()["series"][0]
    assert real["raw_count"] == 0 and real["missing_reason"] == "no_values_in_range"
    assert syn["raw_count"] == 3600 and syn["data"] == "synthetic"


def test_series_received_basis(client, va, run_ids):
    r = client.get(f"/api/vehicles/{va}/series", params={
        "run_id": run_ids["midnight"], "parameter_ids": "P8", "time_basis": "received"}).json()
    st = r["series"][0]["stats"]
    assert r["time_basis"] == "received" and st["last"] > "2026-12-10T16:00:00Z"   # delayed upload


def test_series_unit_split_by_run(client, va, run_ids):
    r = client.get(f"/api/vehicles/{va}/series", params={"run_id": run_ids["overlap_real"],
                                                          "parameter_ids": "P25"}).json()
    assert [x["unit"] for x in r["series"]] == ["psi"] and r["notes"] == []


def test_trips(client, va, run_ids):
    t = client.get(f"/api/vehicles/{va}/trips", params={"date": "2026-12-10"}).json()
    trips = {x["run_id"]: x for x in t["trips"]}
    g = trips[run_ids["gap"]]["track"]
    assert g["segment_count"] == 2                          # GNSS gap is not bridged
    assert 25_000 < g["distance_m"] < 32_000
    assert all(len(seg) <= 3000 for seg in g["segments"])
    nognss = client.get(f"/api/vehicles/{va}/trips", params={"run_id": run_ids["synthetic_nognss"],
                                                              "data": "synthetic"}).json()
    assert nognss["trips"][0]["track"] is None


def _csv(resp):
    text = resp.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def test_export_default_excludes_position(client, va, run_ids):
    r = client.get(f"/api/vehicles/{va}/export.csv", params={"run_id": run_ids["gap"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = _csv(r)
    pids = {x["parameter_id"] for x in rows}
    assert "gnss.latitude" not in pids and "gnss.longitude" not in pids and "gnss.speed" in pids
    assert {x["data_class"] for x in rows} == {"real"}
    assert {x["record_kind"] for x in rows} == {"observation", "gap", "event"}
    p8 = next(x for x in rows if x["parameter_id"] == "P8")
    assert p8["unit"] == "rpm" and p8["parameter_name"] == "Engine Speed" and p8["captured_at_utc"].endswith("Z")


def test_export_position_requires_explicit_opt_in(client, va, run_ids):
    base = f"/api/vehicles/{va}/export.csv"
    assert client.get(base, params={"run_id": run_ids["gap"], "parameter_ids": "gnss.latitude"}).status_code == 422
    r = client.get(base, params={"run_id": run_ids["gap"], "parameter_ids": "gnss.latitude,gnss.longitude",
                                 "include_position": "true", "include_markers": "false"})
    pids = {x["parameter_id"] for x in _csv(r)}
    assert pids == {"gnss.latitude", "gnss.longitude"}


def test_export_synthetic_and_date_range(client, va):
    r = client.get(f"/api/vehicles/{va}/export.csv", params={"data": "synthetic", "from_date": "2026-12-12",
                                                             "to_date": "2026-12-12", "parameter_ids": "P8"})
    rows = _csv(r)
    assert rows and {x["data_class"] for x in rows} == {"synthetic"}
    assert all(x["captured_at_local(Asia/Tokyo)"].startswith("2026-12-12") for x in rows)


def test_export_row_limit(pg, va, run_ids):
    s = make_settings(pg["web_url"], export_max_rows=1000)
    db = Database(s)
    with logged_in(create_app(s, db), "owner") as c:
        r = c.get(f"/api/vehicles/{va}/export.csv", params={"run_id": run_ids["gap"]})
        assert r.status_code == 413 and r.json()["error"]["code"] == "export_too_large"
    db.close()


def test_markers_follow_data_class(client, va):
    p = {"parameter_ids": "P8", "from": "2026-12-12T00:30:00Z", "to": "2026-12-12T02:00:00Z"}
    real = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "real"}).json()["markers"]
    syn = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "synthetic"}).json()["markers"]
    assert real and {m["data"] for m in real} == {"real"}
    assert syn and {m["data"] for m in syn} == {"synthetic"}


def test_agent_markers_android_wire(client, va, run_ids):
    """Android sends event/gap with source_kind='agent' in real and synthetic runs alike."""
    syn = client.get(f"/api/vehicles/{va}/runs/{run_ids['synthetic']}").json()["markers"]
    assert syn and {m["source_kind"] for m in syn} == {"agent"}          # raw value kept
    assert {m["data"] for m in syn} == {"synthetic"}
    assert {m["kind"] for m in syn} == {"event", "gap"}
    mixed = client.get(f"/api/vehicles/{va}/runs/{run_ids['mixed']}").json()["markers"]
    assert mixed and {m["data"] for m in mixed} == {"unknown"}
    # series markers: a synthetic run's agent markers never appear as real
    p = {"parameter_ids": "P8", "from": "2026-12-12T00:30:00Z", "to": "2026-12-12T02:00:00Z"}
    real = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "real"}).json()["markers"]
    assert not {m["record_id"] for m in real} & {m["record_id"] for m in syn}
    s2 = client.get(f"/api/vehicles/{va}/series", params={**p, "data": "synthetic"}).json()["markers"]
    assert {m["record_id"] for m in syn} <= {m["record_id"] for m in s2}
    # unknown markers are kept (labelled) in both filters
    pm = {"parameter_ids": "P8", "run_id": run_ids["mixed"]}
    for data in ("real", "synthetic"):
        ms = client.get(f"/api/vehicles/{va}/series", params={**pm, "data": data}).json()["markers"]
        assert {m["data"] for m in ms} == {"unknown"} and len(ms) == len(mixed)


def test_export_agent_marker_class(client, va, run_ids):
    base = f"/api/vehicles/{va}/export.csv"
    rows = _csv(client.get(base, params={"run_id": run_ids["synthetic"], "data": "synthetic"}))
    marks = [x for x in rows if x["record_kind"] != "observation"]
    assert marks and {(x["source_kind"], x["data_class"]) for x in marks} == {("agent", "synthetic")}
    real_rows = _csv(client.get(base, params={"run_id": run_ids["synthetic"], "data": "real"}))
    assert real_rows == []
    rows = _csv(client.get(base, params={"run_id": run_ids["mixed"], "data": "real"}))
    marks = [x for x in rows if x["record_kind"] != "observation"]
    assert marks and {x["data_class"] for x in marks} == {"unknown"}
    assert {x["data_class"] for x in rows if x["record_kind"] == "observation"} == {"real"}


def test_trips_break_at_coordless_gnss(client, va, run_ids):
    t = client.get(f"/api/vehicles/{va}/trips", params={"run_id": run_ids["mixed"], "data": "real"}).json()
    tr = t["trips"][0]["track"]
    # samples 30 and 60 have speed/altitude only; 100-109 have no fix at all
    assert tr["segment_count"] == 4
    assert tr["fixes_dropped"] == 2
    assert tr["fixes_used"] == 180 - 10 - 2


def test_runs_marker_counts_are_per_run(client, va, owner):
    """Runs of one day are aggregated together: markers stay with their own run and only
    within a day of its observations."""
    items = client.get(f"/api/vehicles/{va}/runs", params={"limit": 200}).json()["items"]
    want = {str(r[0]): (r[1], r[2]) for r in owner.execute(
        """SELECT run_id, count(*) FILTER (WHERE kind='gap'), count(*) FILTER (WHERE kind='event')
           FROM v1_records WHERE vehicle_id=%s GROUP BY run_id""", (va,))}
    assert {i["run_id"]: (i["gap_records"], i["event_records"]) for i in items} == want
    assert any(g for g, _ in want.values()) and any(not g for g, _ in want.values())


def test_removed_vehicle_is_not_shown(client, owner, vb):
    def ids():
        return [v["vehicle_id"] for v in client.get("/api/vehicles").json()["items"]]
    assert vb in ids()
    owner.execute("UPDATE v1_vehicles SET removed_at=now() WHERE vehicle_id=%s", (vb,))
    try:
        assert vb not in ids()
        assert client.get(f"/api/vehicles/{vb}/runs").status_code == 404
    finally:
        owner.execute("UPDATE v1_vehicles SET removed_at=NULL WHERE vehicle_id=%s", (vb,))
    assert vb in ids()


@pytest.mark.parametrize("tz", ["Asia/Tokyo", "UTC", "America/New_York"])
@pytest.mark.parametrize("shift", [0, 37 * 60 + 0.5])
def test_calendar_equals_the_raw_records(pg, va, tz, shift):
    """Also for segments that cross midnight or an end of the range."""
    with psycopg.connect(pg["owner_url"], row_factory=psycopg.rows.dict_row) as db:
        db.execute("SET search_path = public")
        span = db.execute("SELECT min(captured_at) AS lo, max(captured_at) AS hi FROM v1_records WHERE vehicle_id=%s",
                          (va,)).fetchone()
        lo, hi = span["lo"] + timedelta(seconds=shift), span["hi"] - timedelta(seconds=shift)
        raw = db.execute("""SELECT (captured_at AT TIME ZONE %s)::date::text AS date, count(DISTINCT run_id) AS runs,
              count(*) FILTER (WHERE kind='observation' AND source_kind<>'synthetic') AS real,
              count(*) FILTER (WHERE kind='observation' AND source_kind='synthetic') AS synth,
              count(*) FILTER (WHERE kind='gap') AS gaps
            FROM v1_records WHERE vehicle_id=%s AND captured_at >= %s AND captured_at < %s
            GROUP BY 1 ORDER BY 1""", (tz, va, lo, hi)).fetchall()
        got = calendar(db, va, tz, lo, hi)
    assert len(raw) > 2
    assert [(d["date"], d["runs"], d["real_observations"], d["synthetic_observations"], d["gap_records"])
            for d in got] == [tuple(r.values()) for r in raw]
