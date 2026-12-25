"""Whole-drive analysis (get_drive_report / find_moments) and the ten-second summaries.

Synthetic data only, written through the real ingest API. Every result from the summaries is
compared with the same number computed from the raw rows.
"""
import json
import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from product_v1 import read_model as rm
from product_v1 import store
from product_v1.principal import Principal
from product_v1.read_model import MockReadModel, _common as c, analysis, fixtures as f, pg
from test_product_v1_read_model import client, code, make_device, obs, post, reader, register  # noqa: F401

T0 = datetime(2026, 12, 1, 0, 0, 3, 250000, tzinfo=timezone.utc)


def iso(at):
    return at.isoformat()


@pytest.fixture(scope="module")
def drive(client):  # noqa: F811
    """Two runs. Run 1: two ECU item sets (the second without P13), GNSS, a few synthetic rows."""
    rnd = random.Random(7)
    dev = make_device(client)
    ecu = register(dev, (("rpm", "rpm"), ("knock", "deg"), ("P13", "%"), ("iam", "x")))
    ecu2 = register(dev, (("rpm", "rpm"), ("knock", "deg")))
    gnss = register(dev, (("gnss.latitude", "deg"), ("gnss.longitude", "deg"), ("gnss.speed", "m/s")), "gnss")
    run, run2, segs = uuid4(), uuid4(), [uuid4() for _ in range(5)]
    raw, batch = [], []

    def add(r, prof, seg, at, values, source="ecu"):
        rec = obs(prof, len(raw), seg, at, values, source)
        raw.append({"run": r, "seg": seg, "at": at, "source": source, "values": values, "rec": rec})
        batch.append(rec)

    for i in range(600):                                    # 0.25 s apart
        knock = -2.0 if 200 <= i < 206 or 300 <= i < 303 else 0.0
        values = {"rpm": 800.0 + rnd.randrange(3000), "knock": knock, "iam": 1.0}
        if i % 3:
            values["P13"] = rnd.random() * 100
        if i < 400:
            add(run, ecu, segs[0], T0 + timedelta(seconds=i * .25), values)
        else:
            add(run, ecu2, segs[1], T0 + timedelta(seconds=i * .25), {k: values[k] for k in ("rpm", "knock")})
        if i % 4 == 0:
            add(run, gnss, segs[2], T0 + timedelta(seconds=i * .25, milliseconds=90),
                {"gnss.latitude": .01, "gnss.longitude": .02, "gnss.speed": float(i)}, "device_sensor")
        if i % 50 == 0:
            add(run, ecu, segs[3], T0 + timedelta(seconds=i * .25, milliseconds=40),
                {"rpm": 9999.0, "knock": -9.0}, "synthetic")
    rnd.shuffle(batch)                                       # late and out of order across batches
    batches = [batch[i:i + 100] for i in range(0, len(batch), 100)]
    for b in batches:
        post(dev, run, b)
    batch.clear()
    for i in range(40):
        add(run2, ecu2, segs[4], T0 + timedelta(hours=1, seconds=i), {"rpm": 1000.0 + i, "knock": 0.0})
    post(dev, run2, batch)
    return {"dev": dev, "vid": dev["vehicle"], "p": reader(dev), "run": run, "run2": run2, "segs": segs,
            "raw": raw, "batches": batches}


def brute(rows, pid):
    xs = [r["values"][pid] for r in rows if pid in r["values"]]
    return len(xs), min(xs), max(xs), sum(xs) / len(xs)


def test_resent_batches_do_not_change_the_summaries(drive):
    def state():
        with store.connect() as db:
            return db.execute("""SELECT * FROM v1_value_buckets WHERE vehicle_id=%s
                ORDER BY segment_id,parameter_id,synthetic,bucket_start""", (drive["vid"],)).fetchall()
    before = state()
    assert sum(r["n"] for r in before) == sum(len(r["values"]) for r in drive["raw"])
    assert post(drive["dev"], drive["run"], drive["batches"][0])["inserted_count"] == 0
    # half old, half new: only the new half may be added
    at = T0 + timedelta(hours=2)
    prof = drive["raw"][0]["rec"]["profile_revision_id"]
    run, seg = uuid4(), uuid4()
    first = [obs(prof, i, seg, at + timedelta(seconds=i), {"rpm": 1.0}, "synthetic") for i in range(4)]
    more = [obs(prof, 4 + i, seg, at + timedelta(seconds=i), {"rpm": 3.0}, "synthetic") for i in range(4)]
    post(drive["dev"], run, first)
    post(drive["dev"], run, first[2:] + more)
    with store.connect() as db:
        got = db.execute("""SELECT sum(n) AS n, sum(total) AS t, min(lo) AS lo, max(hi) AS hi
            FROM v1_value_buckets WHERE run_id=%s""", (run,)).fetchone()
    assert (got["n"], got["t"], got["lo"], got["hi"]) == (8, 16.0, 1.0, 3.0)
    assert [r for r in state() if r["run_id"] != run] == before


def test_segment_summary_equals_the_raw_rows(drive):
    """After late, shuffled and resent batches; gap/event records are not counted."""
    seg, ids = drive["segs"][0], [str(uuid4()) for _ in range(2)]
    post(drive["dev"], drive["run"], [
        {"record_id": ids[i], "kind": kind, "segment_id": str(seg), "source_kind": "agent",
         "captured_at": iso(T0 - timedelta(hours=1)), "event_type": "test", "data": {}} for i, kind in enumerate(("gap", "event"))])
    columns = "segment_id,source_kind,sensor_kind,vehicle_id,run_id,n,first_at,last_at,first_received,last_received"
    with store.connect() as db:
        kept = db.execute(f"SELECT {columns} FROM v1_segment_summary WHERE vehicle_id=%s ORDER BY 1,2,3",
                          (drive["vid"],)).fetchall()
        raw = db.execute("""SELECT segment_id, source_kind, COALESCE(sensor_kind,'ecu') AS sensor_kind,
              vehicle_id, run_id, count(*) AS n, min(captured_at) AS first_at, max(captured_at) AS last_at,
              min(received_at) AS first_received, max(received_at) AS last_received
            FROM v1_records WHERE vehicle_id=%s AND kind='observation'
            GROUP BY 1,2,3,4,5 ORDER BY 1,2,3""", (drive["vid"],)).fetchall()
    assert kept == raw and len(kept) >= 5


SCOPES = [
    {}, {"run": True}, {"seg": [0]}, {"seg": [1, 2]},
    {"from": 0, "to": 200}, {"from": 12.6, "to": 97.3}, {"from": 31, "to": 33.5}, {"from": 18, "to": 23},
    {"run": True, "from": 6.75, "to": 146.75}, {"run": True, "from": 50}, {"run": True, "to": 50},
]


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize("synth,filters", [
    (False, {}), (True, {}), (True, {"source_kinds": ["synthetic"]}),
    (True, {"source_kinds": ["ecu"]}), (False, {"sensor_kinds": ["gnss"]}),
    (True, {"source_kinds": ["ecu", "synthetic"], "sensor_kinds": ["ecu"]})])
def test_stats_from_summaries_equal_the_raw_rows(drive, monkeypatch, scope, synth, filters):
    monkeypatch.setattr(pg, "_now", lambda: T0 + timedelta(hours=1, minutes=30))
    lo = None if "from" not in scope else T0 + timedelta(seconds=scope["from"])
    hi = None if "to" not in scope else T0 + timedelta(seconds=scope["to"])
    arg = {k: v for k, v in {
        "run_ids": [str(drive["run"])] if scope.get("run") else None,
        "segment_ids": [str(drive["segs"][i]) for i in scope["seg"]] if "seg" in scope else None,
        "from": lo and iso(lo), "to": hi and iso(hi)}.items() if v}
    out = rm.get_telemetry_stats(drive["p"], vehicle_id=drive["vid"], scope=arg, filters=filters,
                                 include_synthetic=synth, select={"parameter_ids": ["rpm", "P13", "gnss.speed"]})
    rows = [r for r in drive["raw"]
            if (not scope.get("run") or r["run"] == drive["run"])
            and ("seg" not in scope or r["seg"] in [drive["segs"][i] for i in scope["seg"]])
            and (lo is None or r["at"] >= lo) and (hi is None or r["at"] <= hi)
            and (synth or r["source"] != "synthetic")
            and ("source_kinds" not in filters or r["source"] in filters["source_kinds"])
            and ("sensor_kinds" not in filters
                 or ("gnss" if "gnss.speed" in r["values"] else "ecu") in filters["sensor_kinds"])]
    for pid, groups in out["stats"].items():
        have = [r for r in rows if pid in r["values"]]
        if not have:
            assert groups == []
            continue
        g, = groups
        n, low, high, mean = brute(have, pid)
        assert (g["count"], g["min"], g["max"]) == (n, low, high) and g["mean"] == pytest.approx(mean)
        assert g["first_captured_at"] == c.iso(min(r["at"] for r in have))
        assert g["last_captured_at"] == c.iso(max(r["at"] for r in have))


def test_report_defaults_to_the_newest_run_and_matches_the_raw_rows(drive):
    newest = rm.get_drive_report(drive["p"], vehicle_id=drive["vid"])
    assert [r["run_id"] for r in newest["runs"]] == [str(drive["run2"])]
    out = rm.get_drive_report(drive["p"], vehicle_id=drive["vid"], run_ids=[str(drive["run"])], points=6)
    json.dumps(out, allow_nan=False)
    rows = [r for r in drive["raw"] if r["run"] == drive["run"] and r["source"] != "synthetic"]
    got = {p["parameter_id"]: p for p in out["parameters"]}
    assert set(got) == {"rpm", "knock", "P13", "iam", "gnss.speed"}          # never coordinates by default
    assert analysis.NOTE_POSITION in out["notes"]
    starts = [c.parse_time(s["from"], "x") for s in out["slices"]]
    assert len(starts) <= 6 and all(s["run"] == 0 for s in out["slices"])
    for pid, p in got.items():
        n, low, high, mean = brute(rows, pid)
        assert p["count"] == n and p["min"] == pytest.approx(low, rel=1e-4)
        assert p["max"] == pytest.approx(high, rel=1e-4) and p["mean"] == pytest.approx(mean, rel=1e-4)
        if low == high:
            assert p["series"] is None
            continue
        for i, start in enumerate(starts):
            part = [r for r in rows if pid in r["values"]
                    and start <= r["at"] < start + timedelta(seconds=out["slice_seconds"])]
            if not part:
                assert p["series"]["mean"][i] is None and p["series"]["max"][i] is None
                continue
            _, low, high, mean = brute(part, pid)
            assert p["series"]["mean"][i] == pytest.approx(mean, rel=1e-4)
            assert (p["series"]["min"][i], p["series"]["max"][i]) == pytest.approx((low, high), rel=1e-4)
    segments = out["runs"][0]["segments"]
    assert [set(s["parameter_ids"]) for s in segments if s["sensor_kind"] == "ecu"] == [
        {"rpm", "knock", "P13", "iam"}, {"rpm", "knock"}]


def test_report_over_several_runs_skips_the_time_between_them(drive):
    out = rm.get_drive_report(drive["p"], vehicle_id=drive["vid"], parameter_ids=["rpm", "nope"],
                              **{"from": iso(T0 - timedelta(hours=1)), "to": iso(T0 + timedelta(hours=1, minutes=30))})
    assert [r["run_id"] for r in out["runs"]] == [str(drive["run"]), str(drive["run2"])]
    assert out["no_values"] == ["nope"]
    assert len(out["slices"]) < 40 and {s["run"] for s in out["slices"]} == {0, 1}
    rpm, = out["parameters"]
    assert None not in rpm["series"]["mean"]
    assert rpm["count"] == sum("rpm" in r["values"] and r["source"] != "synthetic" for r in drive["raw"])
    totals = rm.get_drive_report(drive["p"], vehicle_id=drive["vid"], points=0)
    assert totals["slices"] == [] and "series" not in totals["parameters"][0]


def test_report_shrinks_the_number_of_steps_for_many_items(drive, monkeypatch):
    monkeypatch.setattr(analysis, "MAX_CELLS", 20)
    out = rm.get_drive_report(drive["p"], vehicle_id=drive["vid"], run_ids=[str(drive["run"])])
    assert analysis.NOTE_FEWER_POINTS in out["notes"] and len(out["slices"]) <= 4


def moments(drive, conditions, **kw):
    kw.setdefault("run_ids", [str(drive["run"])])
    return rm.find_moments(drive["p"], vehicle_id=drive["vid"], conditions=[
        dict(zip(("parameter_id", "op", "value"), x)) for x in conditions], **kw)


def test_moments_are_found_with_the_other_values_at_that_time(drive):
    out = moments(drive, [("knock", "<", 0)], context_parameter_ids=["rpm", "gnss.speed", "P13"], around_seconds=.5)
    json.dumps(out, allow_nan=False)
    assert [(m["from"], m["records"]) for m in out["moments"]] == [
        (c.iso(T0 + timedelta(seconds=50)), 6), (c.iso(T0 + timedelta(seconds=75)), 3)]
    assert not out["truncated"] and out["next_from"] is None
    m = out["moments"][0]
    lo, hi = T0 + timedelta(seconds=49.5), T0 + timedelta(seconds=51.75)
    near = [r for r in drive["raw"] if lo <= r["at"] <= hi and r["source"] != "synthetic"]
    for pid in ("knock", "rpm", "gnss.speed", "P13"):
        _, low, high, mean = brute(near, pid)
        got = m["values"][pid]
        assert (got["min"], got["max"], got["mean"]) == pytest.approx((low, high, mean), rel=1e-4)
    assert moments(drive, [("knock", "<", 0), ("rpm", ">", 100000)])["moments"] == []
    assert moments(drive, [("P13", ">=", 0), ("gnss.speed", ">", 0)])["moments"] == []   # never in one observation
    synthetic = moments(drive, [("knock", "<", -5)], include_synthetic=True)
    assert synthetic["moments"] and moments(drive, [("knock", "<", -5)])["moments"] == []


@pytest.mark.parametrize("limit,buckets", [(50, 3), (4, 180), (7, 2)])
def test_continuing_from_next_from_finds_every_matching_record_once(drive, monkeypatch, limit, buckets):
    monkeypatch.setattr(analysis, "MAX_CANDIDATE_BUCKETS", buckets)
    expected = [r["at"] for r in drive["raw"] if r["run"] == drive["run"] and r["source"] == "ecu"
                and r["values"].get("rpm", 0) > 2500]
    records, starts, extra = 0, [], {}
    for _ in range(200):
        out = moments(drive, [("rpm", ">", 2500)], limit=limit, merge_gap_seconds=.3, **extra)
        records += sum(m["records"] for m in out["moments"])
        starts += [m["from"] for m in out["moments"]]
        if not out["truncated"]:
            break
        extra = {"from": out["next_from"]}
    assert records == len(expected) and starts == sorted(set(starts)) and starts[0] == c.iso(min(expected))


def test_moments_within_a_range_of_one_item(drive):
    expected = [r["at"] for r in drive["raw"] if r["run"] == drive["run"] and r["source"] == "ecu"
                and 2000 < r["values"].get("rpm", 0) < 2500]
    out = moments(drive, [("rpm", ">", 2000), ("rpm", "<", 2500)], limit=50)
    assert expected and not out["truncated"]
    assert sum(m["records"] for m in out["moments"]) == len(expected)


def test_moments_do_not_read_the_scattered_value_table(drive):
    """v1_values is locked here, so a query that touches it runs into the time limit."""
    expected = moments(drive, [("rpm", ">", 0)], context_parameter_ids=["knock"])
    with store.connect() as db:
        db.execute("LOCK TABLE v1_values IN ACCESS EXCLUSIVE MODE")
        assert moments(drive, [("rpm", ">", 0)], context_parameter_ids=["knock"]) == expected


def test_long_moment_limits_its_context(drive):
    out = moments(drive, [("rpm", ">", 0)], around_seconds=0)
    m, = out["moments"]
    assert m["records"] == 600 and analysis.NOTE_CONTEXT in out["notes"]


def test_scope_and_arguments(drive, client):  # noqa: F811
    other = make_device(client)
    good = {"conditions": [{"parameter_id": "rpm", "op": ">", "value": 1}]}
    for fn, extra in ((rm.get_drive_report, {}), (rm.find_moments, good)):
        assert code(fn, drive["p"], vehicle_id=other["vehicle"], **extra).code == "not_found"
        # another vehicle's run is simply not there
        assert not (fn(reader(other), vehicle_id=other["vehicle"], run_ids=[str(drive["run"])], **extra)
                    .get("runs") or [])
        empty = fn(reader(other), vehicle_id=other["vehicle"], **extra)
        assert not empty.get("runs") and not empty.get("moments")
        planner = Principal("ci|p", frozenset({"planner"}), frozenset({drive["dev"]["vid"]}))
        assert code(fn, planner, vehicle_id=drive["vid"], **extra).code == "forbidden"
        for bad, expected in (({"from": "2026-01-01T00:00:00Z", "to": "2026-12-01T00:00:00Z"}, "limit_exceeded"),
                              ({"from": "2026-01-02T00:00:00Z", "to": "2026-01-01T00:00:00Z"}, "invalid_argument"),
                              ({"run_ids": ["x"]}, "invalid_argument"), ({"nope": 1}, "invalid_argument")):
            assert code(fn, drive["p"], vehicle_id=drive["vid"], **{**extra, **bad}).code == expected
    for conditions in ([], [{"parameter_id": "rpm", "op": "=", "value": 1}],
                       [{"parameter_id": "rpm", "op": ">", "value": float("nan")}],
                       [{"parameter_id": "a'b", "op": ">", "value": 1}], [{"op": ">", "value": 1}]):
        assert code(rm.find_moments, drive["p"], vehicle_id=drive["vid"], conditions=conditions).code == "invalid_argument"


def test_position_that_is_not_shared_stays_hidden(drive):
    viewer = Principal("ci|viewer", frozenset({"reader"}), frozenset({drive["dev"]["vid"]}),
                       position_hidden=frozenset({drive["dev"]["vid"]}))
    at = {"vehicle_id": drive["vid"], "run_ids": [str(drive["run"])]}
    for pid in ("gnss.latitude", "gnss.longitude"):
        assert code(rm.get_drive_report, viewer, parameter_ids=["rpm", pid], **at).code == "position_not_shared"
        # Refused whether or not it would match: the answer itself would tell the position.
        for value in (-1, 1):
            assert code(rm.find_moments, viewer, conditions=[{"parameter_id": pid, "op": ">", "value": value}],
                        **at).code == "position_not_shared"
        assert code(rm.find_moments, viewer, conditions=[{"parameter_id": "rpm", "op": ">", "value": 0}],
                    context_parameter_ids=[pid], **at).code == "position_not_shared"
    out = rm.get_drive_report(viewer, **at)
    assert "gnss.speed" in json.dumps(out) and "gnss.latitude" not in json.dumps(out)
    assert analysis.NOTE_POSITION_HIDDEN in out["notes"] and analysis.NOTE_POSITION not in out["notes"]


def test_mock_and_postgres_give_the_same_answers(client):  # noqa: F811
    """The mock's data, stored through ingest, must give what the mock gives."""
    data = f.build_dataset()
    dev = make_device(client)
    profs, ids = {}, {}
    for prid, p in data["profiles"].items():
        if p["vehicle_id"] == f.VEHICLE_1:
            profs[prid] = register(dev, [(k, u) for k, (_, u) in p["params"].items()],
                                   None if p["sensor_kind"] == "ecu" else p["sensor_kind"])
    for r in data["records"]:
        if r["vehicle_id"] != f.VEHICLE_1:
            continue
        for x in ("run_id", "segment_id"):
            ids.setdefault(r[x], uuid4())
        post(dev, ids[r["run_id"]], [obs(profs[r["profile_revision_id"]], r["sequence"], ids[r["segment_id"]],
                                         r["captured_at"], r["values"], r["source_kind"])])
    mock = MockReadModel(data)
    mp = Principal("m", frozenset({"reader"}), frozenset({f.VEHICLE_1}))
    back = {str(v): str(k) for k, v in ids.items()}

    def same(name, **kw):
        a = getattr(mock, name)(mp, vehicle_id=str(f.VEHICLE_1), **kw)
        if "run_ids" in kw:
            kw = {**kw, "run_ids": [str(ids[f.RUN_1])]}
        text = json.dumps(getattr(rm, name)(reader(dev), vehicle_id=dev["vehicle"], **kw))
        for real, fake in back.items():
            text = text.replace(real, fake)
        b = json.loads(text.replace('"name P8"', '"Engine Speed"').replace('"name P2"', '"Coolant Temp"')
                       .replace('"name P13"', '"Throttle Opening"').replace('"name gnss.speed"', '"Ground speed"'))
        assert json.loads(json.dumps(a)) == b
    run = {"run_ids": [str(f.RUN_1)]}
    same("get_drive_report")
    same("get_drive_report", points=5, **run)
    same("get_drive_report", include_synthetic=True, points=3, **run)
    knock = [{"parameter_id": "P13", "op": ">=", "value": 40}]
    same("find_moments", conditions=knock, context_parameter_ids=["P8", "gnss.speed"], **run)
    same("find_moments", conditions=knock + [{"parameter_id": "P8", "op": "<", "value": 2600}], limit=1, **run)
