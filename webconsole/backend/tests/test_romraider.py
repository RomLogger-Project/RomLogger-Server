"""RomRaider compatible files: the pure row builder, then export.zip?format=romraider."""
from __future__ import annotations

import csv
import io
import re
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
import synthdb
from psycopg.rows import dict_row

from romlogger_web import romraider as rr
from romlogger_web.db import DataError
from romlogger_web.routes import export as rx

T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
DEFS = {1: {"a": ("Speed", "km/h"), "b": ("Timing", "deg"), "c": ("IAM", None)},
        2: {"a": ("Speed", "km/h"), "d": ("Temp", "C")},
        3: {"a": ("Speed", "km/h"), "b": ("Timing", "deg"), "c": ("IAM", None)}}


def rec(ms, prid=1, **vals):
    return T0 + timedelta(milliseconds=ms), prid, list(vals), [float(v) for v in vals.values()]


def build(records):
    files = []
    for x in rr.logs(records, lambda i: DEFS.get(i, {})):
        if isinstance(x, tuple):
            files.append((round((x[0] - T0) / timedelta(milliseconds=1)), [x[1]]))
        else:
            files[-1][1].append(x)
    return [(t, "".join(lines).split("\r\n")[:-1]) for t, lines in files]


def test_header_time_and_numbers():
    assert build([rec(500, a=1, b=2.5, c=1e-05), rec(561.9, b=-0.0, a=1e16, c=0.1 + 0.2)]) == [
        (500, ["Time (msec),Speed (km/h),Timing (degrees),IAM", "0,1,2.5,0.00001",
               "61,10000000000000000,0,0.30000000000000004"])]


def test_items_read_in_turns_repeat_the_last_value():
    recs = [rec(0, a=0, b=1, c=2), rec(100, a=1, b=3), rec(200, a=2, c=4), rec(300, a=3, b=5)]
    assert build(recs)[0][1][1:] == ["0,0,1,2", "100,1,3,2", "200,2,3,4", "300,3,5,4"]
    # rows start once every item has been read
    assert build(recs[1:]) == [(200, ["Time (msec),Speed (km/h),Timing (degrees),IAM", "0,2,3,4", "100,3,5,4"])]


def test_new_file_when_the_items_change_but_not_for_the_same_items():
    recs = [rec(0, a=1, b=1, c=1), rec(100, 3, a=2, b=2, c=2), rec(200, 2, a=3, d=3), rec(300, 1, a=4, b=4, c=4)]
    assert [(t, len(x) - 1) for t, x in build(recs)] == [(0, 2), (200, 1), (300, 1)]


def test_a_value_is_never_repeated_for_longer_than_max_age():
    recs = [rec(0, a=0, b=9, c=0)] + [rec(100 * i, a=i, c=i) for i in range(1, 100)]
    files = build(recs)
    assert [f[1][0] for f in files] == ["Time (msec),Speed (km/h),Timing (degrees),IAM", "Time (msec),Speed (km/h),IAM"]
    assert files[1][0] == 5100 and sum(len(f[1]) - 1 for f in files) == 100      # no row is lost
    # nor over a pause in the recording
    files = build([rec(0, a=0, b=1, c=1), rec(60_000, a=1, b=2), rec(60_100, a=2, c=3)])
    assert [(t, x[1:]) for t, x in files] == [(0, ["0,0,1,1"]), (60_100, ["0,2,2,3"])]


def test_an_item_that_appears_later_starts_a_new_file_without_losing_rows():
    recs = [rec(50 * i, a=i, b=i) for i in range(200)] + [rec(50 * i, a=i, c=i) for i in range(200, 220)]
    files = build(recs)
    assert sum(len(x) - 1 for _, x in files) == 220
    assert files[1][0] == 10_000 and files[1][1][0] == "Time (msec),Speed (km/h),IAM"


def test_labels():
    assert rr.label("x", None, None) == "x" and rr.label("x", " =a\r\nb ", "") == "'=a b"
    h = rr._header(["p", "q", "r"], {"p": ("A,B", "u"), "q": ("N", "u"), "r": ("N", "u")})
    assert next(csv.reader(io.StringIO(h))) == ["Time (msec)", "A,B (u)", "N (u) [q]", "N (u) [r]"]
    assert list(rr.logs([], lambda i: {})) == []


# ------------------------------------------------------------------ endpoint

def get(c, vid, **params):
    r = c.get(f"/api/vehicles/{vid}/export.zip", params={"format": "romraider", **params})
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    return r, z


def table(z, name):
    raw = z.read(name)
    assert not raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\n") == raw.count(b"\r\n")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def ecu_records(owner_url, vid, data="real"):
    with psycopg.connect(owner_url, row_factory=dict_row) as db:
        return db.execute(f"""SELECT r.record_id, r.run_id, r.captured_at,
              (SELECT jsonb_object_agg(parameter_id, value) FROM v1_values v WHERE v.record_id=r.record_id) AS vals
            FROM v1_records r WHERE r.vehicle_id=%s AND r.kind='observation' AND COALESCE(r.sensor_kind,'ecu')='ecu'
              AND r.source_kind {'<>' if data == 'real' else '='} 'synthetic'
            ORDER BY r.run_id, r.captured_at""", (vid,)).fetchall()


@pytest.mark.parametrize("data", ["real", "synthetic"])
def test_every_ecu_record_is_one_row(client, pg, va, data, monkeypatch):
    want = ecu_records(pg["owner_url"], va, data)
    r, z = get(client, va, data=data)
    assert "_romraider_all_" in r.headers["content-disposition"]
    assert all(re.fullmatch(r"romraiderlog_\d{8}_\d{6}(_\d+)?\.csv", n) for n in z.namelist())
    rows = [x for n in z.namelist() for x in table(z, n)]
    assert len(rows) == len(want) > 0
    assert all(v != "" and float(v) is not None for x in rows for v in x.values())
    got = sorted(float(x["Engine Speed (rpm)"]) for x in rows)
    assert got == sorted(w["vals"]["P8"] for w in want)
    assert not any("GNSS" in k or "IMU" in k for x in rows[:1] for k in x)
    monkeypatch.setattr(rx, "STEP_RECORDS", 37)          # steps do not change the files
    assert {n: get(client, va, data=data)[1].read(n) for n in z.namelist()[:1]} == {
        n: z.read(n) for n in z.namelist()[:1]}
    est = client.get(f"/api/vehicles/{va}/export/estimate",
                     params={"format": "romraider", "all_runs": "true", "data": data}).json()
    size = sum(i.file_size for i in z.infolist())
    assert est["rows"] == len(want) and est["max_rows"] is None and 0.3 < est["estimated_bytes"] / size < 3


def test_one_run_and_a_range(client, pg, va):
    runs = {str(x["run_id"]) for x in ecu_records(pg["owner_url"], va)}
    run = sorted(runs)[0]
    want = [x for x in ecu_records(pg["owner_url"], va) if str(x["run_id"]) == run]
    _, z = get(client, va, run_id=run)
    rows = [x for n in z.namelist() for x in table(z, n)]
    assert len(rows) == len(want)
    assert int(table(z, z.namelist()[0])[0]["Time (msec)"]) == 0
    day = want[0]["captured_at"].astimezone(timezone(timedelta(hours=9))).date().isoformat()
    _, z = get(client, va, from_date=day, to_date=day)
    lo = datetime.fromisoformat(day + "T00:00:00+09:00")
    n = sum(lo <= x["captured_at"] < lo + timedelta(days=1) for x in ecu_records(pg["owner_url"], va))
    assert sum(len(table(z, m)) for m in z.namelist()) == n > 0
    base = f"/api/vehicles/{va}/export.zip"
    assert client.get(base, params={"format": "x"}).status_code == 422
    assert client.get(base, params={"format": "romraider", "run_id": str(uuid.uuid4())}).status_code == 404
    other = client.get(f"/api/vehicles/{synthdb.uid('vehicle', 'B')}/export.zip", params={"run_id": run})
    assert other.status_code == 404


def test_interrupted_and_empty(client, va, monkeypatch):
    real, calls = rx._WideReader._read_step, []

    def broken(self, scope, key):
        calls.append(1)
        if len(calls) > 2:
            raise DataError(503, "db_unavailable", "x")
        return real(self, scope, key)
    monkeypatch.setattr(rx._WideReader, "_read_step", broken)
    _, z = get(client, va)
    assert z.namelist()[-1] == "EXPORT_INCOMPLETE.txt"
    monkeypatch.setattr(rx._WideReader, "_read_step", lambda self, scope, key: ([], None))
    assert get(client, va)[1].namelist() == ["NO_ECU_DATA.txt"]
