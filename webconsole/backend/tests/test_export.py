"""CSV export: the SQL-built lines must equal the former Python csv.writer output.

``reference_csv`` below is the pre-W2-B formatter (Python per row), kept here as the
oracle. A separate isolated DB (same synthetic scenario + edge cases: quoting,
formula prefixes, non-string names, float formats, microseconds, DST / half-hour /
second offsets, a late upload past the cut-off) is compared byte for byte.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest
import synthdb
from psycopg.rows import dict_row

from romlogger_web import queries as q
from authutil import logged_in, make_settings
from romlogger_web.app import create_app
from romlogger_web.config import Settings
from romlogger_web.db import Database
from romlogger_web.http import csv_safe
from romlogger_web.queries import export as qx
from romlogger_web.routes import export as rx

from conftest import ADMIN

EDGE_NAMES = [  # (parameter_id, name, unit)
    ("X1", "comma, name", "a,b"), ("X2", 'quote "q" name', '"'), ("X3", "line\nbreak", "cr\rlf"),
    ("X4", "=SUM(A1)", "+1"), ("X5", "-neg", "@at"), ("X6", " lead space", "%"),
    ("X7", "ユニコード名", "°C"), ("X8", 123, True), ("X9", None, None), ("X10", "|pipe", "\ttab"),
]
EDGE_VALUES = [1.0, 1e-05, 1e16, 123456789012345.6, -0.0, 5e-324, 1.7976931348623157e308,
               0.1 + 0.2, -273.15, 1e15]
EDGE_EVENTS = ["plain", "comma,event", "=cmd()", 'q"uote', "multi\nline", "x" * 200, "%evt", "|evt",
               "@evt", "-evt", "+evt", "\tevt", "\rcr", " lead"]
# parameter ids without a definition (no name/unit), incl. every formula prefix
UNDEF_PIDS = ["=undefined", "NODEF", "%pct", "|pipe", "-dash", "+plus", "@at", "a,b", 'q"id']
TZS = ["Asia/Tokyo", "UTC", "America/New_York", "Asia/Kolkata", "Pacific/Chatham", "Africa/Monrovia"]


def _uid(*p):
    return uuid.uuid5(uuid.UUID("0f7c3c55-2f0e-4d3a-9a39-5f2b8f0a1e11"), "/".join(map(str, p)))


def _insert_edge(url: str, vid: str, did: uuid.UUID) -> dict:
    """Edge-case run(s) on vehicle A of the edge DB (owner connection, isolated DB)."""
    vid = uuid.UUID(vid)
    prid = _uid("prof")
    payload = {"profile_revision_id": str(prid), "device_id": str(did), "vehicle_id": str(vid),
               "parameters": [{"parameter_id": p, "name": n, "unit": u} for p, n, u in EDGE_NAMES]}
    runs = {}
    with psycopg.connect(url) as db:
        db.execute("""INSERT INTO v1_profile_revisions(profile_revision_id, device_id, vehicle_id, payload,
                      content_hash) VALUES (%s,%s,%s,%s,%s)""",
                   (prid, did, vid, json.dumps(payload), "e" * 64))
        seq = db.execute("SELECT last_seq FROM v1_ingest_clock WHERE vehicle_id=%s", (vid,)).fetchone()[0]
        for name, start in (("edge", datetime(2026, 12, 20, 1, 2, 3, tzinfo=timezone.utc)),
                            ("edge1971", datetime(1971, 6, 1, 12, 0, 0, 250000, tzinfo=timezone.utc))):
            run, seg = _uid("run", name), _uid("seg", name)
            runs[name] = str(run)
            db.execute("INSERT INTO v1_runs(run_id, device_id, vehicle_id) VALUES (%s,%s,%s)", (run, did, vid))
            db.execute("INSERT INTO v1_segments(segment_id, run_id, profile_revision_id) VALUES (%s,%s,%s)",
                       (seg, run, prid))
            for i, val in enumerate(EDGE_VALUES):
                t = start + timedelta(seconds=i, microseconds=(0 if i % 2 else 123456 * i % 1000000))
                rid = _uid("rec", name, i)
                seq += 1
                db.execute("""INSERT INTO v1_records(record_id, device_id, vehicle_id, run_id, segment_id, kind,
                              sequence, captured_at, source_kind, profile_revision_id, content_hash, payload,
                              ingest_seq, received_at, sensor_kind)
                              VALUES (%s,%s,%s,%s,%s,'observation',%s,%s,'ecu',%s,%s,'{}',%s,%s,NULL)""",
                           (rid, did, vid, run, seg, i, t, prid, hashlib.sha256(str(rid).encode()).hexdigest(),
                            seq, t + timedelta(milliseconds=500)))
                pid = EDGE_NAMES[i % len(EDGE_NAMES)][0]
                db.execute("INSERT INTO v1_values(record_id, parameter_id, value) VALUES (%s,%s,%s)",
                           (rid, pid, val))
                # an undefined parameter id (no name/unit) and a formula-like id
                db.execute("INSERT INTO v1_values(record_id, parameter_id, value) VALUES (%s,%s,%s)",
                           (rid, UNDEF_PIDS[i % len(UNDEF_PIDS)], val))
            for j, ev in enumerate(EDGE_EVENTS):
                rid = _uid("ev", name, j)
                seq += 1
                t = start + timedelta(seconds=30 + j)
                db.execute("""INSERT INTO v1_records(record_id, device_id, vehicle_id, run_id, segment_id, kind,
                              sequence, captured_at, source_kind, profile_revision_id, content_hash, payload,
                              ingest_seq, received_at, sensor_kind)
                              VALUES (%s,%s,%s,%s,NULL,%s,NULL,%s,'ecu',NULL,%s,%s,%s,%s,NULL)""",
                           (rid, did, vid, run, "event" if j % 2 else "gap", t,
                            hashlib.sha256(str(rid).encode()).hexdigest(), json.dumps({"event_type": ev}),
                            seq, t))
        # a late upload: received after any request's cut-off -> never exported nor counted
        late = _uid("late")
        seq += 1
        t = datetime(2026, 12, 20, 1, 2, 50, tzinfo=timezone.utc)
        db.execute("""INSERT INTO v1_records(record_id, device_id, vehicle_id, run_id, segment_id, kind,
                      sequence, captured_at, source_kind, profile_revision_id, content_hash, payload,
                      ingest_seq, received_at, sensor_kind)
                      VALUES (%s,%s,%s,%s,%s,'observation',999,%s,'ecu',%s,%s,'{}',%s,now() + interval '1 day',NULL)""",
                   (late, did, vid, _uid("run", "edge"), _uid("seg", "edge"), t, prid, "f" * 64, seq))
        db.execute("INSERT INTO v1_values(record_id, parameter_id, value) VALUES (%s,'X1',42.0)", (late,))
        db.execute("UPDATE v1_ingest_clock SET last_seq=%s WHERE vehicle_id=%s", (seq, vid))
        db.execute("ANALYZE")
    runs["late_record"] = str(late)
    return runs


@pytest.fixture(scope="module")
def edge(pg):
    name = "rlweb_test_edge_" + secrets.token_hex(3)
    info = synthdb.create(ADMIN, name, "_RLWEB_TEST_PW", 0.0)   # same web password as pg
    owner_url = psycopg.conninfo.make_conninfo(ADMIN, dbname=name)
    web_url = psycopg.conninfo.make_conninfo(ADMIN, dbname=name, user="romlogger_web",
                                             password=os.environ["_RLWEB_TEST_PW"])
    va = info["ids"]["vehicle_a"]
    runs = _insert_edge(owner_url, va, synthdb.uid("device", "A1"))
    s = make_settings(web_url)
    db = Database(s)
    with logged_in(create_app(s, db), "viewer") as c:
        yield {"client": c, "web_url": web_url, "va": va, "runs": runs}
    db.close()
    synthdb.drop(ADMIN, name)


def reference_csv(web_url: str, vid: str, data: str, *, run_id=None, lo=None, hi=None, pids=(),
                  pos=False, markers=True, tz="Asia/Tokyo") -> str:
    """The pre-W2-B Python formatter (csv.writer per row), unchanged."""
    zone = ZoneInfo(tz)
    header = ["record_id", "run_id", "segment_id", "record_kind", "captured_at_utc",
              f"captured_at_local({tz})", "received_at_utc", "data_class", "source_kind",
              "sensor_kind", "parameter_id", "parameter_name", "unit", "value",
              "event_type", "profile_revision_id", "sequence"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    buf.write("\ufeff")
    w.writerow(header)
    with psycopg.connect(web_url, row_factory=dict_row) as conn:
        if run_id is not None:
            span = q.run_span(conn, uuid.UUID(vid), uuid.UUID(run_id))
            lo, hi = span[0], span[1] + timedelta(microseconds=1)
        params = {"v": vid, "lo": lo, "hi": hi, "run": run_id, "pids": list(pids), "pos": pos,
                  "posids": list(q.POSITION_IDS), "markers": markers,
                  "cut": conn.execute("SELECT now() AS t").fetchone()["t"]}
        profs = q.profiles(conn, uuid.UUID(vid))
        for r in conn.execute(qx.export_query(
                data, qx.EXPORT_COLUMNS, "ORDER BY r.captured_at, r.record_id, v.parameter_id"), params):
            name = unit = None
            if r["parameter_id"] is not None:
                name, unit = (profs.get(r["profile_revision_id"]) or {}).get(
                    "params", {}).get(r["parameter_id"], (None, None))
            w.writerow([
                r["record_id"], r["run_id"], r["segment_id"] or "", r["kind"],
                q._iso(r["captured_at"]), r["captured_at"].astimezone(zone).isoformat(),
                q._iso(r["received_at"]), r["data_class"],
                r["source_kind"], r["sensor_kind"] or "", csv_safe(r["parameter_id"]),
                csv_safe(name), csv_safe(unit),
                "" if r["value"] is None else repr(float(r["value"])),
                csv_safe(r["event_type"]), r["profile_revision_id"] or "",
                "" if r["sequence"] is None else r["sequence"]])
    return buf.getvalue()


def _get(c, vid, **params):
    r = c.get(f"/api/vehicles/{vid}/export.csv", params=params, headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200, r.text
    assert "content-encoding" not in r.headers
    return r


@pytest.mark.parametrize("tz", TZS)
def test_edge_run_matches_reference(edge, tz):
    c, va = edge["client"], edge["va"]
    for run in ("edge", "edge1971"):
        rid = edge["runs"][run]
        got = _get(c, va, run_id=rid, tz=tz).content.decode("utf-8")
        assert got == reference_csv(edge["web_url"], va, "real", run_id=rid, tz=tz)
    # sanity: the oracle really exercised quoting / neutralisation / offsets
    got = _get(c, va, run_id=edge["runs"]["edge"], tz=tz).content.decode("utf-8")
    assert '"comma, name","a,b"' in got and "'=SUM(A1),'+1" in got and "'=undefined" in got
    assert "\"line\nbreak\",\"cr\rlf\"" in got and ",123,True," in got and "1e-05" in got
    for cell in (",'%pct,", ",'|pipe,", ",'-dash,", ",'+plus,", ",'@at,", ',"a,b",', ',"q""id",',
                 ",'%evt,", ",'\tevt,", ',"\'\rcr",', ", lead,"):
        assert cell in got, cell


def test_edge_offsets_have_seconds_and_half_hours(edge):
    c, va = edge["client"], edge["va"]
    got = _get(c, va, run_id=edge["runs"]["edge1971"], tz="Africa/Monrovia").text
    assert "-00:44:30," in got   # Liberia used UTC-0:44:30 until 1972
    got = _get(c, va, run_id=edge["runs"]["edge"], tz="Asia/Kolkata").text
    assert "+05:30," in got and "T06:32:03+05:30" in got


@pytest.mark.parametrize("data,markers,pids,pos", [
    ("real", True, (), False), ("real", False, ("P8", "gnss.speed"), False),
    ("synthetic", True, (), False), ("real", True, ("gnss.latitude", "gnss.longitude", "P9"), True),
    ("synthetic", False, ("P8",), False)])
def test_scenario_range_matches_reference(edge, data, markers, pids, pos):
    c, va = edge["client"], edge["va"]
    params = {"data": data, "from_date": "2026-12-10", "to_date": "2026-12-21",
              "include_markers": str(markers).lower(), "include_position": str(pos).lower()}
    if pids:
        params["parameter_ids"] = ",".join(pids)
    r = _get(c, va, **params)
    lo = datetime(2026, 12, 10, tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(timezone.utc)
    hi = datetime(2026, 12, 22, tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(timezone.utc)
    ref = reference_csv(edge["web_url"], va, data, lo=lo, hi=hi, pids=pids, pos=pos, markers=markers)
    assert r.content.decode("utf-8") == ref and ref.count("\r\n") > 10
    assert int(r.headers["x-export-rows"]) == len(list(csv.reader(io.StringIO(ref)))) - 1


def test_late_upload_past_cutoff_is_neither_counted_nor_streamed(edge):
    c, va = edge["client"], edge["va"]
    r = _get(c, va, run_id=edge["runs"]["edge"])
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert edge["runs"]["late_record"] not in {x["record_id"] for x in rows}
    assert int(r.headers["x-export-rows"]) == len(rows)
    est = c.get(f"/api/vehicles/{va}/export/estimate", params={"run_id": edge["runs"]["edge"]}).json()
    assert est["rows"] == len(rows)


def test_gzip_transfer_is_the_same_csv(edge):
    c, va = edge["client"], edge["va"]
    url = f"/api/vehicles/{va}/export.csv"
    params = {"from_date": "2026-12-10", "to_date": "2026-12-21"}
    plain = _get(c, va, **params).content
    with c.stream("GET", url, params=params, headers={"Accept-Encoding": "gzip"}) as r:
        assert r.headers["content-encoding"] == "gzip" and "Accept-Encoding" in r.headers["vary"]
        raw = b"".join(r.iter_raw())
    assert gzip.decompress(raw) == plain and len(raw) < len(plain) / 4
    # q=0 refuses gzip
    r = c.get(url, params=params, headers={"Accept-Encoding": "gzip;q=0, identity"})
    assert "content-encoding" not in r.headers and r.content == plain


def test_estimate(edge):
    c, va = edge["client"], edge["va"]
    base = f"/api/vehicles/{va}/export"
    p = {"from_date": "2026-12-10", "to_date": "2026-12-21"}
    est = c.get(base + "/estimate", params=p).json()
    r = _get(c, va, **p)
    assert est["rows"] == int(r.headers["x-export-rows"]) and est["over_limit"] is False
    assert est["max_rows"] == Settings(database_url=None).export_max_rows
    assert 0.5 < est["estimated_bytes"] / len(r.content) < 2.0
    assert 0 < est["estimated_gzip_bytes"] < est["estimated_bytes"]
    # same validation as the download
    assert c.get(base + "/estimate", params={"run_id": edge["runs"]["edge"],
                                             "parameter_ids": "gnss.latitude"}).status_code == 422
    assert c.get(base + "/estimate", params={}).status_code == 422
    assert c.get(base + "/estimate", params={"from_date": "2026-10-01", "to_date": "2026-12-31"}).status_code == 422


def test_estimate_over_limit(edge):
    s = make_settings(edge["web_url"], export_max_rows=1000)
    db = Database(s)
    with logged_in(create_app(s, db), "viewer") as c:
        p = {"from_date": "2026-12-10", "to_date": "2026-12-21"}
        est = c.get(f"/api/vehicles/{edge['va']}/export/estimate", params=p).json()
        assert est["over_limit"] is True and est["rows"] > 1000
        r = c.get(f"/api/vehicles/{edge['va']}/export.csv", params=p)
        assert r.status_code == 413 and r.json()["error"]["code"] == "export_too_large"
    db.close()


def test_unknown_time_zone_is_rejected_before_streaming(edge):
    c, va = edge["client"], edge["va"]
    r = c.get(f"/api/vehicles/{va}/export.csv", params={"run_id": edge["runs"]["edge"], "tz": "Mars/Olympus"})
    assert r.status_code == 422


def test_accepts_gzip_parsing():
    class R:
        def __init__(self, v):
            self.headers = {"accept-encoding": v} if v is not None else {}
    assert rx._accepts_gzip(R("gzip, deflate, br"))
    assert rx._accepts_gzip(R("br;q=1.0, gzip;q=0.8"))
    assert not rx._accepts_gzip(R("gzip;q=0"))
    assert not rx._accepts_gzip(R("identity"))
    assert not rx._accepts_gzip(R(None))
    assert not rx._accepts_gzip(R("x-gzip"))
