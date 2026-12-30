"""S2 (#69) read model on real PostgreSQL 16 — synthetic data only.

Data is written through the real product ingest API (device Bearer) and read
back through ``product_v1.read_model`` with a Principal (never the device
token). Coordinates are fake open-ocean points near 0°N 0°E. "ecu" and
"device_sensor" rows are fabricated fixtures that only exercise provenance.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import hashlib
import json
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from product_v1 import api, store
from product_v1 import read_model as rm
from product_v1.principal import Principal
from product_v1.read_model import _common as c
from product_v1.read_model import pg
from product_v1.read_model import ReadError

ROOT = "/api/agent/v1"
SECRET = "ci-only-read-cursor-secret-0123456789abcdef"


@pytest.fixture(autouse=True)
def cursor_secret(monkeypatch):
    monkeypatch.setenv("READ_CURSOR_SECRET", SECRET)


@pytest.fixture(scope="module")
def client():
    store.require_schema()
    with TestClient(api.app) as cl:
        yield cl


def make_device(client, display="Synthetic vehicle (S2 CI)"):
    vehicle_id, device_id = uuid4(), uuid4()
    token = "ci_read_" + uuid4().hex + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle_id, display))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device_id, vehicle_id, hashlib.sha256(token.encode()).hexdigest()))
    return {"vehicle": str(vehicle_id), "vid": vehicle_id, "device": str(device_id),
            "client": client, "headers": {"Authorization": "Bearer " + token}}


def register(dev, params, sensor_kind=None, names=None):
    body = {"protocol_version": 1, "device_id": dev["device"], "vehicle_id": dev["vehicle"],
            "profile_revision_id": str(uuid4()), "logger_definition_fingerprint": "ci-s2",
            "parameters": [{"parameter_id": p, "name": (names or {}).get(p, "name " + p), "unit": u} for p, u in params]}
    if sensor_kind:
        body["sensor_kind"] = sensor_kind
    r = dev["client"].put(f"{ROOT}/profile-revisions/{body['profile_revision_id']}",
                          json=body, headers=dev["headers"])
    assert r.status_code == 201, r.text
    return body["profile_revision_id"]


def obs(prof, seq, seg, at, values, source="ecu", rid=None):
    return {"kind": "observation", "record_id": str(rid or uuid4()), "segment_id": str(seg),
            "sequence": seq, "captured_at": at.isoformat().replace("+00:00", "Z"),
            "source_kind": source, "profile_revision_id": prof,
            "values": [{"parameter_id": k, "value": v} for k, v in values.items()]}


def post(dev, run, records):
    body = {"protocol_version": 1, "batch_id": str(uuid4()), "device_id": dev["device"],
            "vehicle_id": dev["vehicle"], "run_id": str(run), "records": records}
    r = dev["client"].post(f"{ROOT}/telemetry/batches", json=body, headers=dev["headers"])
    assert r.status_code == 200, r.text
    return r.json()


def reader(*devs, roles=("reader",), subject=None):
    return Principal(subject or "ci|" + uuid4().hex, frozenset(roles),
                     frozenset(d["vid"] for d in devs))


def code(fn, *a, **kw):
    with pytest.raises(ReadError) as exc:
        fn(*a, **kw)
    return exc.value


@pytest.fixture
def car(client):
    """One vehicle with ECU (two profiles, unit conflict on P8), GNSS and synthetic rows."""
    dev = make_device(client)
    other = make_device(client, "Synthetic vehicle (other)")
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    ecu = register(dev, (("P8", "rpm"), ("P2", "C"), ("P13", "%")))
    ecu_alt = register(dev, (("P8", "rev/s"),))
    gnss = register(dev, (("gnss.latitude", "deg"), ("gnss.longitude", "deg")), "gnss")
    run, seg, seg_alt, seg_g, seg_s = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    recs = []
    for i in range(20):
        vals = {"P8": 1000.0 + i, "P2": 80.0}
        if i % 5:
            vals["P13"] = float(i)           # every 5th row: P13 not measured
        recs.append(obs(ecu, i, seg, t0 + timedelta(seconds=i), vals))
    post(dev, run, recs)
    post(dev, run, [obs(ecu_alt, 100 + i, seg_alt, t0 + timedelta(seconds=30 + i), {"P8": 20.0 + i})
                    for i in range(5)])
    post(dev, run, [obs(gnss, 200 + i, seg_g, t0 + timedelta(seconds=i, milliseconds=500),
                        {"gnss.latitude": 0.01 * i, "gnss.longitude": -0.01 * i},
                        source="device_sensor") for i in range(4)])
    srun = uuid4()
    post(dev, srun, [obs(ecu, i, seg_s, t0 + timedelta(seconds=60 + i),
                         {"P8": 9999.0, "P2": 99.0, "P13": 99.0}, source="synthetic")
                     for i in range(3)])
    oecu = register(other, (("P8", "rpm"),))
    orun = uuid4()
    post(other, orun, [obs(oecu, i, uuid4(), t0 + timedelta(seconds=i), {"P8": 5.0})
                       for i in range(3)])
    return {"dev": dev, "other": other, "t0": t0, "run": run, "srun": srun, "orun": orun,
            "ecu": ecu, "ecu_alt": ecu_alt, "gnss": gnss, "seg": seg, "seg_g": seg_g}


def window(car, seconds=3600):
    return {"from": car["t0"].isoformat(), "to": (car["t0"] + timedelta(seconds=seconds)).isoformat()}


# ---- scope / authorization ---------------------------------------------------
def test_scope_other_vehicle_unknown_and_role(car):
    p = reader(car["dev"])
    other, unknown = car["other"]["vehicle"], str(uuid4())
    for fn, extra in ((rm.get_vehicle_status, {}), (rm.list_parameters, {}),
                      (rm.list_measurement_runs, {}),
                      (rm.query_telemetry, {"select": {"parameter_ids": ["P8"]}}),
                      (rm.get_telemetry_stats, {"select": {"parameter_ids": ["P8"]}})):
        a, b = code(fn, p, vehicle_id=other, **extra), code(fn, p, vehicle_id=unknown, **extra)
        assert a.code == b.code == "not_found" and a.message == b.message
    # Allowed in the principal but absent in the DB: still the same not_found.
    ghost = Principal("ci|ghost", frozenset({"reader"}), frozenset({uuid4()}))
    assert code(rm.list_parameters, ghost, vehicle_id=str(next(iter(ghost.vehicle_ids)))).code == "not_found"
    planner = reader(car["dev"], roles=("planner",))
    assert code(rm.list_vehicles, planner).code == "forbidden"
    assert code(rm.get_vehicle_status, planner, vehicle_id=car["dev"]["vehicle"]).code == "forbidden"
    assert rm.list_vehicles(Principal("ci|none", frozenset({"reader"}), frozenset())) == {"vehicles": []}
    listed = rm.list_vehicles(p)["vehicles"]
    assert [v["vehicle_id"] for v in listed] == [car["dev"]["vehicle"]]
    assert listed[0]["display_name"] == "Synthetic vehicle (S2 CI)" and listed[0]["last_received_at"]


def test_other_vehicle_rows_never_leak(car):
    both = reader(car["dev"], car["other"])
    q = rm.query_telemetry(both, vehicle_id=car["dev"]["vehicle"], scope=window(car),
                           select={"parameter_ids": ["P8"]}, limit=5000)
    runs = {r["run_id"] for r in q["rows"]}
    assert str(car["orun"]) not in runs and runs == {str(car["run"])}


# ---- query_telemetry ---------------------------------------------------------
def test_query_values_missing_and_provenance(car):
    p = reader(car["dev"])
    q = rm.query_telemetry(p, vehicle_id=car["dev"]["vehicle"], scope=window(car),
                           select={"parameter_ids": ["P8", "P13", "gnss.latitude"]}, limit=5000)
    assert q["columns"] == ["captured_at", "record_id", "P8", "P13", "gnss.latitude"]
    assert q["returned"] == 20 + 5 + 4 and q["next_cursor"] is None and q["truncated"] is False
    assert q["snapshot_reference"].startswith("ingest_seq:")
    assert not q["quality"]["contains_synthetic"] and q["quality"]["unit_conflicts"] == ["P8"]
    first = q["rows"][0]
    assert first["values"]["P13"] == {"value": None, "unit": "%", "missing_reason": "not_measured"}
    assert first["values"]["gnss.latitude"]["missing_reason"] == "not_in_profile"
    assert first["source_kind"] == "ecu" and first["sensor_kind"] == "ecu" and not first["synthetic"]
    g = [r for r in q["rows"] if r["sensor_kind"] == "gnss"]
    assert len(g) == 4 and all(r["source_kind"] == "device_sensor" for r in g)
    assert g[0]["values"]["P8"]["missing_reason"] == "not_in_profile"
    alt = [r for r in q["rows"] if r["profile_revision_id"] == car["ecu_alt"]]
    assert {r["values"]["P8"]["unit"] for r in alt} == {"rev/s"}
    times = [(r["captured_at"], r["record_id"]) for r in q["rows"]]
    assert times == sorted(times)
    # Missing values are never 0 / interpolated
    assert all(r["values"]["P13"]["value"] is None for r in q["rows"]
               if r["values"]["P13"]["missing_reason"])


def test_synthetic_excluded_by_default_and_flagged_when_included(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    base = {"vehicle_id": vid, "scope": window(car), "select": {"parameter_ids": ["P8"]}}
    assert all(not r["synthetic"] for r in rm.query_telemetry(p, **base)["rows"])
    q = rm.query_telemetry(p, include_synthetic=True, **base)
    synth = [r for r in q["rows"] if r["synthetic"]]
    assert len(synth) == 3 and q["quality"]["contains_synthetic"]
    assert all(r["source_kind"] == "synthetic" for r in synth)
    only = rm.query_telemetry(p, include_synthetic=True, filters={"source_kinds": ["synthetic"]},
                              **base)
    assert only["returned"] == 3
    assert code(rm.query_telemetry, p, filters={"source_kinds": ["synthetic"]},
                **base).code == "invalid_argument"


def test_filters_run_segment_sensor_and_legacy_null_sensor_kind(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    # Simulate a pre-0004 row: sensor_kind NULL must be presented as "ecu".
    with store.connect() as db:
        db.execute("""UPDATE v1_records SET sensor_kind=NULL WHERE segment_id=%s AND sequence=3""",
                   (car["seg"],))
    q = rm.query_telemetry(p, vehicle_id=vid, scope={"segment_ids": [str(car["seg"])]},
                           select={"parameter_ids": ["P8"]}, filters={"sensor_kinds": ["ecu"]})
    assert q["returned"] == 20 and all(r["sensor_kind"] == "ecu" for r in q["rows"])
    g = rm.query_telemetry(p, vehicle_id=vid, scope={"run_ids": [str(car["run"])]},
                           select={"parameter_ids": ["P8", "gnss.latitude"]},
                           filters={"sensor_kinds": ["gnss"], "source_kinds": ["device_sensor"]})
    assert g["returned"] == 4
    d = rm.query_telemetry(p, vehicle_id=vid, scope=window(car), select={"parameter_ids": ["P8"]},
                           order={"by": "captured_at", "direction": "desc"}, limit=3)
    ts = [r["captured_at"] for r in d["rows"]]
    assert ts == sorted(ts, reverse=True)


def test_cursor_pages_complete_and_stable_against_late_arrivals(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    args = {"vehicle_id": vid, "scope": {"run_ids": [str(car["run"])]},
            "select": {"parameter_ids": ["P8", "P2"]}, "limit": 4}
    full = rm.query_telemetry(p, **{**args, "limit": 5000})
    seen, cur, pages = [], None, 0
    while True:
        page = rm.query_telemetry(p, **args, **({"cursor": cur} if cur else {}))
        seen += [r["record_id"] for r in page["rows"]]
        pages += 1
        if pages == 1:
            # A late, *older* capture arrives after the first page: it must not
            # shift later pages (snapshot bound), and appears in a new query.
            post(car["dev"], car["run"], [obs(car["ecu"], 500, car["seg"],
                                              car["t0"] + timedelta(seconds=15.25), {"P8": 1.0})])
        cur = page["next_cursor"]
        assert page["truncated"] == (cur is not None)
        if not cur:
            break
    assert seen == [r["record_id"] for r in full["rows"]] and len(seen) == len(set(seen))
    again = rm.query_telemetry(p, **{**args, "limit": 5000})
    assert again["returned"] == full["returned"] + 1
    assert again["snapshot_reference"] != full["snapshot_reference"]


def test_cursor_binding_tamper_and_expiry(car, monkeypatch):
    p, vid = reader(car["dev"], car["other"]), car["dev"]["vehicle"]
    args = {"vehicle_id": vid, "scope": window(car), "select": {"parameter_ids": ["P8"]}, "limit": 2}
    cur = rm.query_telemetry(p, **args)["next_cursor"]
    assert cur
    assert rm.query_telemetry(p, **args, cursor=cur)["returned"] == 2
    bad = [
        (p, {**args, "select": {"parameter_ids": ["P2"]}}),
        (p, {**args, "limit": 3}),
        (p, {**args, "include_synthetic": True}),
        (p, {**args, "vehicle_id": car["other"]["vehicle"]}),
        (Principal("ci|someone-else", frozenset({"reader"}), p.vehicle_ids), args),
    ]
    for who, a in bad:
        assert code(rm.query_telemetry, who, **a, cursor=cur).code == "invalid_cursor"
    body, mac = cur.split(".")
    raw = json.loads(c._unb64(body))
    raw["n"] += 1000
    forged = c._b64(json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()) + "." + mac
    assert code(rm.query_telemetry, p, **args, cursor=forged).code == "invalid_cursor"
    assert code(rm.query_telemetry, p, **args, cursor="x.y").code == "invalid_cursor"
    real = time.time
    monkeypatch.setattr(c.time, "time", lambda: real() + c.CURSOR_TTL_SECONDS + 5)
    assert code(rm.query_telemetry, p, **args, cursor=cur).code == "invalid_cursor"
    monkeypatch.setattr(c.time, "time", real)
    monkeypatch.setenv("READ_CURSOR_SECRET", "x" * 40)
    assert code(rm.query_telemetry, p, **args, cursor=cur).code == "invalid_cursor"
    monkeypatch.delenv("READ_CURSOR_SECRET")
    assert code(rm.query_telemetry, p, **args).code == "unavailable"   # cannot issue a cursor
    assert rm.query_telemetry(p, **{**args, "limit": 5000})["next_cursor"] is None


def test_cursor_keeps_default_window(client):
    """Omitted from/to resolve once; later pages reuse the signed window."""
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"),))
    run, seg = uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    post(dev, run, [obs(prof, i, seg, now - timedelta(seconds=10 - i), {"P8": float(i)})
                    for i in range(6)])
    p = reader(dev)
    args = {"vehicle_id": dev["vehicle"], "select": {"parameter_ids": ["P8"]}, "limit": 2}
    first = rm.query_telemetry(p, **args)
    got = [r["record_id"] for r in first["rows"]]
    cur = first["next_cursor"]
    while cur:
        page = rm.query_telemetry(p, **args, cursor=cur)
        got += [r["record_id"] for r in page["rows"]]
        cur = page["next_cursor"]
    assert len(got) == 6


def test_response_byte_limit_cuts_pages_without_losing_rows(car, monkeypatch):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    monkeypatch.setattr(c, "MAX_RESPONSE_BYTES", c.RESPONSE_HEADROOM + 1024 + 2500)
    args = {"vehicle_id": vid, "scope": window(car), "select": {"parameter_ids": ["P8"]}}
    first = rm.query_telemetry(p, **args)
    assert 0 < first["returned"] < first["limit"] and first["truncated"] and first["next_cursor"]
    total, cur = first["returned"], first["next_cursor"]
    while cur:
        page = rm.query_telemetry(p, **args, cursor=cur)
        total += page["returned"]
        cur = page["next_cursor"]
    assert total == 25   # 20 + 5 ECU rows; GNSS rows do not declare P8


def test_limits_and_unsupported(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    sel = {"parameter_ids": ["P8"]}
    many = {"parameter_ids": [f"P{i}" for i in range(81)]}
    cases = [
        ({"select": many}, "limit_exceeded"),
        ({"select": sel, "limit": 5001}, "limit_exceeded"),
        ({"select": sel, "scope": {"from": "2026-12-01T00:00:00Z", "to": "2026-12-09T00:00:00Z"}},
         "limit_exceeded"),
        ({"select": sel, "scope": {"from": "2026-12-01T00:00:00"}}, "invalid_argument"),
        ({"select": sel, "where": {"field": "P8", "op": "gt", "value": 1}}, "unsupported"),
        ({"select": sel, "anchor": {"record_id": str(uuid4())}}, "unsupported"),
        ({"select": sel, "scope": {"task_ids": []}}, "unsupported"),
        ({"select": {"parameter_ids": []}}, "invalid_argument"),
        ({"select": {"parameter_ids": ["bad id"]}}, "invalid_argument"),
        ({"select": sel, "bogus": 1}, "invalid_argument"),
        ({"select": sel, "order": {"by": "sequence", "direction": "asc"}}, "unsupported"),
    ]
    for extra, expected in cases:
        err = code(rm.query_telemetry, p, vehicle_id=vid, **extra)
        assert err.code == expected, (extra, err.to_dict())
    assert code(rm.get_vehicle_status, p, vehicle_id=vid, window_seconds=3601).code == "limit_exceeded"
    assert code(rm.get_telemetry_stats, p, vehicle_id=vid, select=sel, limit=10).code == "unsupported"
    assert code(rm.list_measurement_runs, p, vehicle_id=vid, limit=201).code == "limit_exceeded"
    assert code(rm.query_telemetry, p, vehicle_id="not-a-uuid", select=sel).code == "invalid_argument"


# ---- stats -------------------------------------------------------------------
def test_stats_grouped_by_unit_never_mixed(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    s = rm.get_telemetry_stats(p, vehicle_id=vid, scope=window(car),
                               select={"parameter_ids": ["P8", "P13", "nope"]})
    p8 = {g["unit"]: g for g in s["stats"]["P8"]}
    assert set(p8) == {"rpm", "rev/s"} and s["quality"]["unit_conflicts"] == ["P8"]
    assert p8["rpm"]["count"] == 20 and p8["rpm"]["min"] == 1000.0 and p8["rpm"]["max"] == 1019.0
    assert p8["rpm"]["mean"] == pytest.approx(1009.5)
    assert p8["rev/s"]["count"] == 5 and p8["rev/s"]["profile_revision_ids"] == [car["ecu_alt"]]
    assert s["stats"]["P13"][0]["count"] == 16          # missing rows are not counted as 0
    assert s["stats"]["nope"] == [] and not s["quality"]["contains_synthetic"]
    with_s = rm.get_telemetry_stats(p, vehicle_id=vid, scope=window(car), include_synthetic=True,
                                    select={"parameter_ids": ["P8"]})
    assert with_s["quality"]["contains_synthetic"]


def test_duplicate_resend_is_not_double_counted(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    before = rm.get_telemetry_stats(p, vehicle_id=vid, scope=window(car),
                                    select={"parameter_ids": ["P2"]})["stats"]["P2"][0]["count"]
    with store.connect() as db:
        rows = db.execute("""SELECT payload FROM v1_records WHERE segment_id=%s ORDER BY sequence
                             LIMIT 3""", (car["seg"],)).fetchall()
    res = post(car["dev"], car["run"], [r["payload"] for r in rows])
    assert res["duplicate_count"] == 3
    after = rm.get_telemetry_stats(p, vehicle_id=vid, scope=window(car),
                                   select={"parameter_ids": ["P2"]})["stats"]["P2"][0]["count"]
    assert before == after == 20


# ---- live status -------------------------------------------------------------
def test_vehicle_status_latest_by_capture_time_window_stale_and_device(client):
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"), ("P2", "C")))
    gn = register(dev, (("gnss.latitude", "deg"), ("gnss.longitude", "deg")), "gnss")
    run, seg, segg = uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    newest = uuid4()
    post(dev, run, [obs(prof, 0, seg, now - timedelta(seconds=30), {"P8": 800.0, "P2": 70.0}),
                    obs(prof, 1, seg, now - timedelta(seconds=2), {"P8": 3000.0}, rid=newest)])
    # Older capture delivered later must not become "latest".
    post(dev, run, [obs(prof, 2, seg, now - timedelta(seconds=20), {"P8": 1.0, "P2": 71.0})])
    post(dev, run, [obs(gn, 3, segg, now - timedelta(seconds=1),
                        {"gnss.latitude": 0.25, "gnss.longitude": 0.25}, source="device_sensor")])
    post(dev, run, [obs(prof, 4, seg, now - timedelta(seconds=1), {"P8": 9999.0}, source="synthetic")])
    status = {"protocol_version": 1, "device_id": dev["device"], "vehicle_id": dev["vehicle"],
              "reported_at": now.isoformat(), "agent_version": "ci", "logger_state": "logging",
              "acquisition": {"last_observed_at": None, "recent_hz": 1.0, "drop_count": 0},
              "spool": {"unacked_records": 0, "pending_bytes": 0}}
    assert client.post(f"{ROOT}/status", json=status, headers=dev["headers"]).status_code == 200
    p = reader(dev)
    s = rm.get_vehicle_status(p, vehicle_id=dev["vehicle"], parameter_ids=["P8", "P2", "P99"],
                              window_seconds=60)
    p8 = s["latest"]["P8"]
    assert p8["value"] == 3000.0 and p8["record_id"] == str(newest) and not p8["synthetic"]
    assert p8["unit"] == "rpm" and p8["stale"] is False and 0 <= p8["age_seconds"] < 60
    p2 = s["latest"]["P2"]
    assert p2["value"] == 71.0 and p2["stale"] is True and p2["record_id"] != p8["record_id"]
    assert s["latest"]["P99"]["missing_reason"] == "no_data" and s["latest"]["P99"]["value"] is None
    w = s["window_stats"]["P8"]
    assert w["count"] == 3 and w["min"] == 1.0 and w["max"] == 3000.0 and w["unit"] == "rpm"
    assert s["device"]["state"]["logger_state"] == "logging"
    assert "token" not in json.dumps(s["device"])
    assert any("different observations" in n for n in s["notes"])
    auto = rm.get_vehicle_status(p, vehicle_id=dev["vehicle"])
    assert set(auto["latest"]) == {"P8", "P2", "gnss.latitude", "gnss.longitude"}
    assert auto["latest"]["gnss.latitude"]["sensor_kind"] == "gnss"
    synth = rm.get_vehicle_status(p, vehicle_id=dev["vehicle"], parameter_ids=["P8"],
                                  include_synthetic=True)
    assert synth["latest"]["P8"]["value"] == 9999.0 and synth["latest"]["P8"]["synthetic"] is True
    empty = make_device(client)
    e = rm.get_vehicle_status(reader(empty), vehicle_id=empty["vehicle"])
    assert e["latest"] == {} and e["device"] is None


# ---- catalog -----------------------------------------------------------------
def test_list_parameters_and_runs(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    params = {x["parameter_id"]: x for x in rm.list_parameters(p, vehicle_id=vid)["parameters"]}
    assert params["P8"]["units_seen"] == ["rev/s", "rpm"]
    assert sorted(params["P8"]["profile_revision_ids"]) == sorted([car["ecu"], car["ecu_alt"]])
    assert params["gnss.latitude"]["sensor_kind"] == "gnss" and params["P13"]["last_captured_at"]
    only_g = rm.list_parameters(p, vehicle_id=vid, sensor_kind="gnss")["parameters"]
    assert {x["parameter_id"] for x in only_g} == {"gnss.latitude", "gnss.longitude"}
    runs = rm.list_measurement_runs(p, vehicle_id=vid)
    assert [r["run_id"] for r in runs["runs"]] == [str(car["run"])] and runs["next_cursor"] is None
    r0 = runs["runs"][0]
    assert r0["observation_count"] == 29 and len(r0["segments"]) == 3
    assert {s["sensor_kind"] for s in r0["segments"]} == {"ecu", "gnss"}
    both = rm.list_measurement_runs(p, vehicle_id=vid, include_synthetic=True, limit=1)
    assert len(both["runs"]) == 1 and both["next_cursor"]
    nxt = rm.list_measurement_runs(p, vehicle_id=vid, include_synthetic=True, limit=1,
                                   cursor=both["next_cursor"])
    assert {both["runs"][0]["run_id"], nxt["runs"][0]["run_id"]} == {str(car["run"]), str(car["srun"])}
    assert code(rm.list_measurement_runs, p, vehicle_id=vid, limit=2,
                cursor=both["next_cursor"]).code == "invalid_cursor"


def test_the_list_of_runs_does_not_read_the_records(car):
    """v1_records is locked here, so a query that touches it runs into the time limit."""
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    calls = [{}, {"include_synthetic": True}, {"include_synthetic": True, "limit": 1}]
    expected = [rm.list_measurement_runs(p, vehicle_id=vid, **x)["runs"] for x in calls]
    with store.connect() as db:
        db.execute("LOCK TABLE v1_records IN ACCESS EXCLUSIVE MODE")
        assert [rm.list_measurement_runs(p, vehicle_id=vid, **x)["runs"] for x in calls] == expected


def test_later_pages_of_the_list_of_runs_ignore_what_arrived_since(client):
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"),))
    p, t0 = reader(dev), datetime(2026, 12, 2, tzinfo=timezone.utc)
    old, mid, new, seg = uuid4(), uuid4(), uuid4(), [uuid4() for _ in range(5)]
    for i, run in enumerate((old, mid, new)):
        post(dev, run, [obs(prof, n, seg[i], t0 + timedelta(hours=i, seconds=n), {"P8": 1.0}) for n in range(3)])
    whole = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"])["runs"]
    page = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"], limit=1)
    post(dev, old, [obs(prof, 3, seg[0], t0 + timedelta(hours=9), {"P8": 1.0}),       # grows past the others
                    obs(prof, 4, seg[3], t0 + timedelta(hours=9, seconds=1), {"P8": 1.0})])
    post(dev, uuid4(), [obs(prof, 0, seg[4], t0 + timedelta(minutes=30), {"P8": 1.0})])  # a run not seen before
    got = page["runs"]
    while page["next_cursor"]:
        page = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"], limit=1, cursor=page["next_cursor"])
        got += page["runs"]
    assert got == whole and [r["run_id"] for r in got] == [str(new), str(mid), str(old)]
    again = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"])["runs"]
    assert again[0]["run_id"] == str(old) and again[0]["observation_count"] == 5 and len(again) == 4


def test_items_without_recent_values_do_not_scan_the_records(client, monkeypatch):
    """Items that stopped, or never had a value, stay fast in a long recording that declares them."""
    dev = make_device(client)
    p, vid = reader(dev), dev["vehicle"]
    silent = [f"ecu.silent_{i}" for i in range(40)]
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    prof = register(dev, [("ecu.old", "C"), ("ecu.now", "rpm")] + [(x, "u") for x in silent])
    run, seg = uuid4(), uuid4()
    first = obs(prof, 0, seg, t0, {"ecu.old": 80.0, "ecu.now": 1.0})
    post(dev, run, [first])
    # The silent items do have values on another vehicle.
    other = make_device(client, "Synthetic vehicle (other)")
    oprof = register(other, [(x, "u") for x in silent])
    post(other, uuid4(), [obs(oprof, 0, uuid4(), t0, {x: 7.0 for x in silent})])
    with store.connect() as db:
        db.execute("""WITH r AS (
              INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,kind,sequence,
                captured_at,source_kind,profile_revision_id,content_hash,payload,ingest_seq)
              SELECT gen_random_uuid(),%s,%s,%s,%s,'observation',n,%s+n*interval '50 ms','ecu',%s,
                repeat('0',64),'{}',n FROM generate_series(100,40099) n RETURNING record_id)
            INSERT INTO v1_values(record_id,parameter_id,value) SELECT record_id,'ecu.now',2 FROM r""",
                   (dev["device"], vid, run, seg, t0, prof))
        db.execute("UPDATE v1_ingest_clock SET last_seq=40099 WHERE vehicle_id=%s", (vid,))
    end = t0 + timedelta(hours=1)
    post(dev, run, [obs(prof, 50000, seg, end, {"ecu.now": 3.0})])
    monkeypatch.setattr(c, "STATEMENT_TIMEOUT_MS", 1000)   # scanning per item takes several seconds

    params = {x["parameter_id"]: x for x in rm.list_parameters(p, vehicle_id=vid)["parameters"]}
    assert params["ecu.old"]["last_captured_at"] == c.iso(t0)
    assert params["ecu.now"]["last_captured_at"] == c.iso(end)
    assert all(params[x]["last_captured_at"] is None for x in silent)

    unknown = [f"ecu.unknown_{i}" for i in range(20)]      # not in any profile of the vehicle
    latest = rm.get_vehicle_status(p, vehicle_id=vid,
                                   parameter_ids=["ecu.old", *silent, *unknown])["latest"]
    assert latest["ecu.old"]["value"] == 80.0 and latest["ecu.old"]["unit"] == "C"
    assert latest["ecu.old"]["record_id"] == first["record_id"]
    assert all(latest[x]["value"] is None for x in (*silent, *unknown))


def test_latest_value_order_inside_a_batch_late_arrival_and_synthetic(client):
    dev = make_device(client)
    p, vid = reader(dev), dev["vehicle"]
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    prof = register(dev, (("P8", "rpm"),))
    run, seg = uuid4(), uuid4()

    def value(**kw):
        cell = rm.get_vehicle_status(p, vehicle_id=vid, parameter_ids=["P8"], **kw)["latest"]["P8"]
        last = rm.list_parameters(p, vehicle_id=vid, **kw)["parameters"][0]["last_captured_at"]
        assert last == cell.get("captured_at")
        return cell["value"]

    # Newest capture first in the batch; another UTC offset must not matter.
    newest = obs(prof, 1, seg, t0 + timedelta(seconds=9), {"P8": 9.0})
    newest["captured_at"] = "2026-12-01T09:00:09+09:00"
    post(dev, run, [newest, obs(prof, 0, seg, t0, {"P8": 1.0})])
    assert value() == 9.0
    post(dev, run, [obs(prof, 2, seg, t0 + timedelta(seconds=5), {"P8": 5.0})])      # late, older
    assert value() == 9.0
    post(dev, run, [obs(prof, 3, seg, t0 + timedelta(seconds=9), {"P8": 9.5})])      # same time: last received
    assert value() == 9.5
    post(dev, run, [obs(prof, 4, seg, t0 + timedelta(seconds=20), {"P8": 99.0}, source="synthetic")])
    assert value() == 9.5 and value(include_synthetic=True) == 99.0
    post(dev, run, [obs(prof, 5, seg, t0 + timedelta(seconds=30), {"P8": 30.0})])
    assert value() == 30.0 and value(include_synthetic=True) == 30.0


# ---- transaction safety ------------------------------------------------------
def test_read_transaction_is_read_only_and_time_bounded(monkeypatch):
    with pytest.raises(ReadError) as ro:
        with pg._read() as db:
            db.execute("CREATE TEMP TABLE s2_should_not_exist(x int)")
    assert ro.value.code == "unavailable"
    assert isinstance(ro.value.__context__, psycopg.errors.ReadOnlySqlTransaction)
    monkeypatch.setattr(c, "STATEMENT_TIMEOUT_MS", 50)
    with pytest.raises(ReadError) as exc:
        with pg._read() as db:
            db.execute("SELECT pg_sleep(1)")
    assert exc.value.code == "timeout"
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    err = code(rm.list_vehicles, Principal("ci|x", frozenset({"reader"}), frozenset({uuid4()})))
    assert err.code == "unavailable" and "127.0.0.1" not in err.message


def test_pg_results_match_contract_shapes(car):
    from test_product_v1_read_model_mock import assert_shape
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    sel = {"parameter_ids": ["P8", "P13", "gnss.latitude"]}
    results = {
        "list_vehicles": rm.list_vehicles(p),
        "get_vehicle_status": rm.get_vehicle_status(p, vehicle_id=vid, parameter_ids=["P8", "X"],
                                                    window_seconds=3600),
        "list_parameters": rm.list_parameters(p, vehicle_id=vid),
        "list_measurement_runs": rm.list_measurement_runs(p, vehicle_id=vid, include_synthetic=True),
        "query_telemetry": rm.query_telemetry(p, vehicle_id=vid, scope=window(car), select=sel),
        "get_telemetry_stats": rm.get_telemetry_stats(p, vehicle_id=vid, scope=window(car), select=sel),
    }
    for name, result in results.items():
        assert_shape(name, result)


# ---- review fixes (統括レビュー @5c9b46e) -------------------------------------
def test_authorization_precedes_argument_checks_and_db(car, monkeypatch):
    p, other = reader(car["dev"]), car["other"]["vehicle"]
    planner = reader(car["dev"], roles=("planner",))
    vid = car["dev"]["vehicle"]
    calls = [(rm.get_vehicle_status, {}), (rm.list_parameters, {}), (rm.list_measurement_runs, {}),
             (rm.query_telemetry, {"select": {"parameter_ids": ["P8"]}}),
             (rm.get_telemetry_stats, {"select": {"parameter_ids": ["P8"]}})]
    for fn, extra in calls:
        assert code(fn, planner, vehicle_id=vid, bogus=1, **extra).code == "forbidden"
        assert code(fn, p, vehicle_id=other, bogus=1, where={}, **extra).code == "not_found"
    assert code(rm.list_vehicles, planner, bogus=1).code == "forbidden"
    # With the database unreachable, scope failures still win over "unavailable".
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    for fn, extra in calls:
        assert code(fn, p, vehicle_id=other, **extra).code == "not_found"


def test_all_db_errors_map_to_safe_unavailable(monkeypatch):
    with pytest.raises(ReadError) as exc:
        with pg._read() as db:
            db.execute("SELECT 1/0 AS secret_marker")
    assert exc.value.code == "unavailable"
    assert "secret_marker" not in exc.value.message and "division" not in exc.value.message
    monkeypatch.delenv("DATABASE_URL")
    err = code(rm.list_vehicles, Principal("ci|x", frozenset({"reader"}), frozenset({uuid4()})))
    assert err.code == "unavailable"


def test_out_of_range_times_are_invalid_argument(car):
    p, vid = reader(car["dev"]), car["dev"]["vehicle"]
    sel = {"parameter_ids": ["P8"]}
    for scope in ({"to": "0001-01-02T00:00:00Z"}, {"from": "0001-01-01T00:00:00+14:00"},
                  {"to": "9999-12-31T23:59:59-14:00"}):
        assert code(rm.query_telemetry, p, vehicle_id=vid, select=sel, scope=scope).code \
            == "invalid_argument", scope
        assert code(rm.get_telemetry_stats, p, vehicle_id=vid, select=sel, scope=scope).code \
            == "invalid_argument", scope


def test_cursor_window_near_7_days_is_not_rechecked(client, monkeypatch):
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"),))
    now = datetime.now(timezone.utc)
    run, seg = uuid4(), uuid4()
    post(dev, run, [obs(prof, i, seg, now - timedelta(seconds=30 - i), {"P8": float(i)})
                    for i in range(6)])
    p = reader(dev)
    args = {"vehicle_id": dev["vehicle"], "select": {"parameter_ids": ["P8"]}, "limit": 2,
            "scope": {"from": (now - c.MAX_RANGE + timedelta(seconds=1)).isoformat()}}
    monkeypatch.setattr(pg, "_now", lambda: now)
    first = rm.query_telemetry(p, **args)
    # Later the clock has advanced: a fresh first page would now exceed 7 days...
    monkeypatch.setattr(pg, "_now", lambda: now + timedelta(seconds=60))
    assert code(rm.query_telemetry, p, **args).code == "limit_exceeded"
    # ...but continuation pages keep the signed window of the first page.
    got, cur = [r["record_id"] for r in first["rows"]], first["next_cursor"]
    while cur:
        page = rm.query_telemetry(p, **args, cursor=cur)
        got += [r["record_id"] for r in page["rows"]]
        cur = page["next_cursor"]
    assert len(got) == len(set(got)) == 6


def test_synthetic_hidden_from_last_received_and_run_segments(client):
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"),))
    p = reader(dev)
    t0 = datetime(2026, 12, 2, tzinfo=timezone.utc)
    run, real_seg, synth_seg = uuid4(), uuid4(), uuid4()
    post(dev, run, [obs(prof, 0, synth_seg, t0, {"P8": 1.0}, source="synthetic")])
    assert rm.list_vehicles(p)["vehicles"][0]["last_received_at"] is None
    assert rm.list_measurement_runs(p, vehicle_id=dev["vehicle"])["runs"] == []
    post(dev, run, [obs(prof, 1, real_seg, t0 + timedelta(seconds=1), {"P8": 2.0})])
    assert rm.list_vehicles(p)["vehicles"][0]["last_received_at"] is not None
    runs = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"])["runs"]
    assert [s["segment_id"] for s in runs[0]["segments"]] == [str(real_seg)]
    assert runs[0]["observation_count"] == 1
    both = rm.list_measurement_runs(p, vehicle_id=dev["vehicle"], include_synthetic=True)["runs"]
    assert {s["segment_id"] for s in both[0]["segments"]} == {str(real_seg), str(synth_seg)}


def test_future_captured_at_is_never_fresh(client):
    """PR #88 review P2: a device clock ahead of the Server must not look fresh.
    The stored original is kept (not rewritten or discarded)."""
    dev = make_device(client)
    prof = register(dev, (("P8", "rpm"), ("P2", "C")))
    run, seg = uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    post(dev, run, [obs(prof, 0, seg, now - timedelta(seconds=1), {"P2": 70.0}),
                    obs(prof, 1, seg, now + timedelta(minutes=10), {"P8": 3000.0})])
    s = rm.get_vehicle_status(reader(dev), vehicle_id=dev["vehicle"], parameter_ids=["P8", "P2"])
    p8, p2 = s["latest"]["P8"], s["latest"]["P2"]
    assert p8["value"] == 3000.0 and p8["age_seconds"] < 0
    assert p8["future_timestamp"] is True and p8["stale"] is True
    assert p2["future_timestamp"] is False and p2["stale"] is False
    assert rm.NOTE_FUTURE_TIMESTAMP in s["notes"] if hasattr(rm, "NOTE_FUTURE_TIMESTAMP") \
        else any("future" in n for n in s["notes"])


def test_reads_fetch_several_pages_at_a_time_and_only_there(client):  # noqa: F811
    """The default waits for one page at a time: the first search after a restart took up to 5 s."""
    from product_v1.read_model import pg
    show = "SELECT current_setting('effective_io_concurrency') AS io, current_setting('statement_timeout') AS t"
    with pg._connect() as db:
        default = db.execute(show).fetchone()["io"]
    with pg._read() as db:
        assert db.execute(show).fetchone() == {"io": "100", "t": "5s"}
        db.execute("COMMIT")
        assert db.execute(show).fetchone()["io"] == default != "100"
