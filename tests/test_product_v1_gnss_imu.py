"""Issue #68: GNSS/IMU observation contract on real PostgreSQL 16.

Synthetic fixtures only. Coordinates are deliberately near (0, 0) in the open
ocean and do not represent any vehicle, person or real trip. No real device
token or position is used or printed.
"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import hashlib
import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from product_v1 import store
from product_v1.api import app

ROOT = "/api/agent/v1"
GNSS_PARAMS = [
    ("gnss.latitude", "Latitude", "deg"), ("gnss.longitude", "Longitude", "deg"),
    ("gnss.altitude", "Altitude (WGS84 ellipsoid)", "m"), ("gnss.speed", "Speed", "m/s"),
    ("gnss.bearing", "Bearing", "deg"), ("gnss.horizontal_accuracy", "H accuracy", "m"),
    ("gnss.vertical_accuracy", "V accuracy", "m"),
]
IMU_PARAMS = [(f"imu.{k}_{a}", f"{k} {a}", u) for k, u in (("accel", "m/s^2"), ("gyro", "rad/s"))
              for a in "xyz"]


def provision(client, label):
    vehicle, device = uuid4(), uuid4()
    token = "ci_gnss_imu_" + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, "synthetic " + label))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, vehicle, hashlib.sha256(token.encode()).hexdigest()))
    return {"client": client, "vehicle": str(vehicle), "device": str(device),
            "headers": {"Authorization": "Bearer " + token}}


def add_device(subject):
    """Second device (e.g. phone) bound to the same vehicle as subject."""
    device, token = uuid4(), "ci_gnss_imu_" + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, subject["vehicle"], hashlib.sha256(token.encode()).hexdigest()))
    return dict(subject, device=str(device), headers={"Authorization": "Bearer " + token})


def profile(s, params, sensor_kind=None):
    body = {"protocol_version": 1, "device_id": s["device"], "vehicle_id": s["vehicle"],
            "profile_revision_id": str(uuid4()),
            "logger_definition_fingerprint": "synthetic-sensor-catalogue-v1",
            "parameters": [{"parameter_id": i, "name": n, "unit": u} for i, n, u in params]}
    if sensor_kind:
        body["sensor_kind"] = sensor_kind
    return body


def register(s, body):
    return s["client"].put(f"{ROOT}/profile-revisions/{body['profile_revision_id']}",
                           json=body, headers=s["headers"])


def obs(profile_id, segment, seq, source, values, at="2026-12-19T00:00:00.000Z", rid=None):
    return {"kind": "observation", "record_id": str(rid or uuid4()), "segment_id": str(segment),
            "sequence": seq, "captured_at": at, "source_kind": source,
            "profile_revision_id": profile_id,
            "values": [{"parameter_id": k, "value": v} for k, v in values.items()]}


def post(s, run, records, batch_id=None):
    return s["client"].post(f"{ROOT}/telemetry/batches", headers=s["headers"], json={
        "protocol_version": 1, "batch_id": str(batch_id or uuid4()), "device_id": s["device"],
        "vehicle_id": s["vehicle"], "run_id": str(run), "records": records})


def stored(run):
    with store.connect() as db:
        return db.execute("""SELECT record_id,sequence,source_kind,captured_at,payload,ingest_seq
            FROM v1_records WHERE run_id=%s ORDER BY sequence""", (str(run),)).fetchall()


GNSS_FIX = {"gnss.latitude": 0.0012, "gnss.longitude": -0.0034, "gnss.altitude": 12.5,
            "gnss.speed": 13.9, "gnss.bearing": 359.9, "gnss.horizontal_accuracy": 3.2,
            "gnss.vertical_accuracy": 5.0}
IMU_SAMPLE = {"imu.accel_x": 0.12, "imu.accel_y": -0.05, "imu.accel_z": 9.81,
              "imu.gyro_x": 0.001, "imu.gyro_y": -0.002, "imu.gyro_z": 0.0}


@pytest.fixture
def env():
    store.require_schema()
    with TestClient(app) as client:
        s = provision(client, "gnss/imu vehicle")
        ecu = profile(s, [("P8", "Engine Speed", "rpm")])
        gnss = profile(s, GNSS_PARAMS, "gnss")
        imu = profile(s, IMU_PARAMS, "imu")
        for body in (ecu, gnss, imu):
            r = register(s, body)
            assert r.status_code == 201, r.text
        yield {**s, "ecu": ecu["profile_revision_id"], "gnss": gnss["profile_revision_id"],
               "imu": imu["profile_revision_id"]}


def test_mixed_rates_late_arrival_and_missing_values_are_stored_raw(env):
    run = uuid4()
    seg_e, seg_g, seg_i = uuid4(), uuid4(), uuid4()
    # ECU ~5 Hz, GNSS 1 Hz, IMU 50 Hz: independent timestamps, one run-wide order counter.
    recs, seq = [], 0
    for ms in range(0, 1000, 20):
        at = f"2026-12-19T00:00:00.{ms:03d}Z"
        recs.append(obs(env["imu"], seg_i, seq, "synthetic_imu", IMU_SAMPLE, at)); seq += 1
        if ms % 200 == 0:
            recs.append(obs(env["ecu"], seg_e, seq, "synthetic", {"P8": 2500.0 + ms}, at)); seq += 1
    gnss_missing_alt = {k: v for k, v in GNSS_FIX.items()
                        if k not in ("gnss.altitude", "gnss.vertical_accuracy")}
    # Older fix (lower sequence, earlier capture, altitude missing) arrives AFTER the newer one.
    older_gnss = obs(env["gnss"], seg_g, seq, "synthetic_gnss", gnss_missing_alt,
                     "2026-12-19T00:00:00.000Z")
    newer_gnss = obs(env["gnss"], seg_g, seq + 1, "synthetic_gnss", GNSS_FIX,
                     "2026-12-19T00:00:00.500Z")
    for chunk in (recs[:32], recs[32:], [newer_gnss], [older_gnss]):
        r = post(env, run, chunk)
        assert r.status_code == 200 and r.json()["status"] == "committed", r.text
    rows = stored(run)
    assert len(rows) == len(recs) + 2
    by_id = {str(r["record_id"]): r for r in rows}
    late = by_id[older_gnss["record_id"]]
    newer = by_id[newer_gnss["record_id"]]
    assert late["source_kind"] == "synthetic_gnss"
    # Missing altitude stays missing: no fill, no interpolation, no zero.
    assert {v["parameter_id"] for v in late["payload"]["values"]} == set(gnss_missing_alt)
    # Acquisition order (sequence, captured_at) is kept independent of arrival (ingest_seq).
    assert late["ingest_seq"] > newer["ingest_seq"]
    assert late["sequence"] < newer["sequence"]
    assert late["captured_at"] < newer["captured_at"]
    # IMU timestamps stay at their own 20 ms grid; ECU rows are not aligned to them.
    imu_times = sorted({r["captured_at"] for r in rows if r["source_kind"] == "synthetic_imu"})
    assert len(imu_times) == 50
    kinds = {r["source_kind"] for r in rows}
    assert kinds == {"synthetic", "synthetic_imu", "synthetic_gnss"}
    with store.connect() as db:
        n = db.execute("""SELECT count(*) AS n FROM v1_values v JOIN v1_records r USING(record_id)
             WHERE r.run_id=%s AND v.parameter_id='gnss.altitude'""", (str(run),)).fetchone()["n"]
    assert n == 1


def test_diagnostic_readback_separates_sensor_and_provenance(env):
    run, seg = uuid4(), uuid4()
    assert post(env, run, [obs(env["gnss"], seg, 0, "gnss", GNSS_FIX)]).status_code == 200
    seg2 = uuid4()
    assert post(env, run, [obs(env["imu"], seg2, 1, "synthetic_imu", IMU_SAMPLE)]).status_code == 200
    got = env["client"].get(f"{ROOT}/telemetry/recent?source_kind=gnss", headers=env["headers"])
    assert got.status_code == 200
    rows = got.json()["rows"]
    assert rows and all(r["source_kind"] == "gnss" for r in rows)
    assert rows[0]["sensor_kind"] == "gnss" and rows[0]["provenance"] == "measured"
    assert rows[0]["profile_revision_id"] == env["gnss"]
    imu = env["client"].get(f"{ROOT}/telemetry/recent?source_kind=synthetic_imu",
                            headers=env["headers"]).json()["rows"]
    assert imu[0]["sensor_kind"] == "imu" and imu[0]["provenance"] == "synthetic"
    bad = env["client"].get(f"{ROOT}/telemetry/recent?source_kind=agent", headers=env["headers"])
    assert bad.status_code == 422


def test_replay_duplicate_and_conflict_keep_atomic_ack(env):
    run, seg = uuid4(), uuid4()
    rec = obs(env["gnss"], seg, 0, "synthetic_gnss", GNSS_FIX)
    assert post(env, run, [rec]).json()["inserted_count"] == 1
    again = post(env, run, [rec])  # lost ACK -> resend with a new batch_id
    assert again.status_code == 200 and again.json()["duplicate_count"] == 1
    changed = dict(rec, values=[{"parameter_id": "gnss.latitude", "value": 0.5},
                                {"parameter_id": "gnss.longitude", "value": 0.5}])
    good = obs(env["imu"], uuid4(), 1, "synthetic_imu", IMU_SAMPLE)
    r = post(env, run, [good, changed])
    assert r.status_code == 409 and r.json()["error"]["code"] == "RECORD_ID_CONFLICT"
    rows = stored(run)
    assert [str(x["record_id"]) for x in rows] == [rec["record_id"]]
    assert rows[0]["payload"]["values"] == rec["values"]
    # Parallel identical resend converges to one copy.
    batch = [obs(env["imu"], uuid4(), 5, "synthetic_imu", IMU_SAMPLE)]
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: post(env, run, batch).status_code, range(4)))
    assert set(codes) <= {200, 409} and 200 in codes
    assert sum(1 for x in stored(run) if x["sequence"] == 5) == 1


@pytest.mark.parametrize("values,code", [
    ({"gnss.latitude": 90.0001, "gnss.longitude": 0.0}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.latitude": 0.0, "gnss.longitude": -180.5}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.latitude": 0.0, "gnss.longitude": 0.0, "gnss.bearing": 360.0}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.speed": -0.1}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.horizontal_accuracy": -1.0}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.latitude": 0.0}, "INCOMPLETE_POSITION"),
])
def test_invalid_gnss_values_reject_whole_batch_without_echoing_position(env, values, code):
    run, seg = uuid4(), uuid4()
    ok = obs(env["imu"], uuid4(), 0, "synthetic_imu", IMU_SAMPLE)
    bad = obs(env["gnss"], seg, 1, "synthetic_gnss", values)
    r = post(env, run, [ok, bad])
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == code and err["details"]["record_id"] == bad["record_id"]
    for v in values.values():
        assert repr(v) not in r.text.replace(bad["record_id"], "")
    assert stored(run) == []


def test_non_finite_and_non_numeric_values_rejected(env):
    run = uuid4()
    for raw in ('NaN', 'Infinity', '"1.0"', 'true', 'null'):
        body = ('{"protocol_version":1,"batch_id":"%s","device_id":"%s","vehicle_id":"%s",'
                '"run_id":"%s","records":[{"kind":"observation","record_id":"%s",'
                '"segment_id":"%s","sequence":0,"captured_at":"2026-12-19T00:00:00Z",'
                '"source_kind":"synthetic_imu","profile_revision_id":"%s",'
                '"values":[{"parameter_id":"imu.accel_x","value":%s}]}]}') % (
            uuid4(), env["device"], env["vehicle"], run, uuid4(), uuid4(), env["imu"], raw)
        r = env["client"].post(f"{ROOT}/telemetry/batches", content=body,
                               headers={**env["headers"], "Content-Type": "application/json"})
        assert r.status_code in (400, 422), (raw, r.status_code)
    assert stored(run) == []


@pytest.mark.parametrize("source,profile_key", [
    ("ecu", "gnss"), ("synthetic", "imu"),          # GNSS/IMU disguised as ECU
    ("gnss", "ecu"), ("synthetic_imu", "ecu"),      # ECU disguised as GNSS/IMU
    ("synthetic_gnss", "imu"), ("imu", "gnss"),     # sensor swap
])
def test_source_kind_must_match_profile_sensor_kind(env, source, profile_key):
    values = {"ecu": {"P8": 1000.0}, "gnss": {"gnss.speed": 1.0},
              "imu": {"imu.gyro_x": 0.1}}[profile_key]
    r = post(env, uuid4(), [obs(env[profile_key], uuid4(), 0, source, values)])
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SOURCE_PROFILE_MISMATCH"


def test_gnss_imu_profile_catalogue_and_units_are_enforced(env):
    wrong_unit = profile(env, [("gnss.speed", "Speed", "km/h")], "gnss")
    r = register(env, wrong_unit)
    assert r.status_code == 422 and r.json()["error"]["code"] == "SENSOR_UNIT_MISMATCH"
    unknown = profile(env, [("imu.magnetometer_x", "Mag", "uT")], "imu")
    r = register(env, unknown)
    assert r.status_code == 422 and r.json()["error"]["code"] == "SENSOR_PARAMETER_UNKNOWN"
    cross = profile(env, [("gnss.latitude", "Lat", "deg")], "imu")
    assert register(env, cross).json()["error"]["code"] == "SENSOR_PARAMETER_UNKNOWN"
    bad_kind = profile(env, [("P8", "RPM", "rpm")], "lidar")
    assert register(env, bad_kind).status_code == 422
    # Observation values must belong to the referenced GNSS profile.
    r = post(env, uuid4(), [obs(env["gnss"], uuid4(), 0, "gnss", {"imu.accel_x": 1.0})])
    assert r.status_code == 422 and r.json()["error"]["code"] == "PARAMETER_MISMATCH"


def test_legacy_ecu_profile_and_batch_unchanged(env):
    """Agents that do not know sensor_kind keep the same hash, ACK and behaviour."""
    legacy = profile(env, [("P8", "Engine Speed", "rpm"), ("P13", "Throttle", "%")])
    assert register(env, legacy).status_code == 201
    with store.connect() as db:
        row = db.execute("SELECT payload,content_hash FROM v1_profile_revisions "
                         "WHERE profile_revision_id=%s", (legacy["profile_revision_id"],)).fetchone()
    assert "sensor_kind" not in row["payload"]
    assert row["content_hash"] == store.digest(legacy)
    replay = register(env, legacy)
    assert replay.status_code == 200 and replay.json()["status"] == "already_registered"
    explicit = dict(legacy, sensor_kind="ecu", profile_revision_id=str(uuid4()))
    assert register(env, explicit).status_code == 201
    run, seg = uuid4(), uuid4()
    r = post(env, run, [obs(legacy["profile_revision_id"], seg, 0, "ecu", {"P8": 800.0}),
                        obs(explicit["profile_revision_id"], uuid4(), 1, "synthetic", {"P13": 3.0})])
    assert r.status_code == 200 and r.json()["inserted_count"] == 2
    # Event/gap source kinds are unchanged (GNSS/IMU values are observations only).
    ev = {"kind": "gap", "record_id": str(uuid4()), "captured_at": "2026-12-19T00:00:01Z",
          "source_kind": "gnss", "event_type": "gnss_fix_lost", "data": {}}
    assert post(env, run, [ev]).status_code == 422
    ev["source_kind"] = "agent"
    assert post(env, run, [ev]).status_code == 200


def test_other_device_and_other_vehicle_isolation(env):
    other = provision(env["client"], "other vehicle")
    # Other vehicle cannot use this vehicle's GNSS profile, nor read its positions.
    r = post(other, uuid4(), [obs(env["gnss"], uuid4(), 0, "gnss", GNSS_FIX)])
    assert r.status_code == 409 and r.json()["error"]["code"] == "PROFILE_SCOPE"
    run = uuid4()
    assert post(env, run, [obs(env["gnss"], uuid4(), 0, "gnss", GNSS_FIX)]).status_code == 200
    rows = env["client"].get(f"{ROOT}/telemetry/recent?source_kind=gnss",
                             headers=other["headers"]).json()["rows"]
    assert rows == []
    # A phone bound to the same vehicle cannot append to the ECU device's run or profile.
    phone = add_device(env)
    r = post(phone, run, [obs(env["gnss"], uuid4(), 1, "gnss", GNSS_FIX)])
    assert r.status_code == 409 and r.json()["error"]["code"] == "RUN_CONFLICT"
    r = post(phone, uuid4(), [obs(env["gnss"], uuid4(), 0, "gnss", GNSS_FIX)])
    assert r.status_code == 409 and r.json()["error"]["code"] == "PROFILE_SCOPE"
    # Spoofed vehicle in body -> 403; revoked/invalid token -> 401.
    spoof = dict(phone, vehicle=other["vehicle"])
    assert post(spoof, uuid4(), [obs(env["gnss"], uuid4(), 0, "gnss", GNSS_FIX)]).status_code == 403
    bad = dict(phone, headers={"Authorization": "Bearer invalid"})
    assert post(bad, uuid4(), [obs(env["gnss"], uuid4(), 0, "gnss", GNSS_FIX)]).status_code == 401
    # The phone's own GNSS run is associated with the same vehicle.
    p = profile(phone, GNSS_PARAMS[:2], "gnss")
    assert register(phone, p).status_code == 201
    prun = uuid4()
    assert post(phone, prun, [obs(p["profile_revision_id"], uuid4(), 0, "gnss",
                                  {"gnss.latitude": 0.0, "gnss.longitude": 0.0})]).status_code == 200
    with store.connect() as db:
        rr = db.execute("SELECT device_id,vehicle_id FROM v1_runs WHERE run_id=%s",
                        (str(prun),)).fetchone()
    assert str(rr["device_id"]) == phone["device"] and str(rr["vehicle_id"]) == env["vehicle"]


def test_sequence_and_segment_invariants_apply_across_sensors(env):
    run, seg = uuid4(), uuid4()
    assert post(env, run, [obs(env["ecu"], seg, 0, "synthetic", {"P8": 900.0})]).status_code == 200
    # Same run+sequence by a GNSS record is still a conflict.
    r = post(env, run, [obs(env["gnss"], uuid4(), 0, "synthetic_gnss", {"gnss.speed": 1.0})])
    assert r.status_code == 409 and r.json()["error"]["code"] == "SEQUENCE_CONFLICT"
    # A segment is bound to one profile: GNSS may not reuse the ECU segment.
    r = post(env, run, [obs(env["gnss"], seg, 1, "synthetic_gnss", {"gnss.speed": 1.0})])
    assert r.status_code == 409 and r.json()["error"]["code"] == "SEGMENT_PROFILE_CONFLICT"


def test_batch_limits_still_apply_to_high_rate_imu(env):
    run, seg = uuid4(), uuid4()
    recs = [obs(env["imu"], seg, i, "synthetic_imu", IMU_SAMPLE) for i in range(129)]
    r = post(env, run, recs)
    assert r.status_code == 422
    r = post(env, run, recs[:128])
    assert r.status_code == 200 and r.json()["inserted_count"] == 128


def test_database_constraint_is_the_last_line_of_defence(env):
    """Even bypassing the API, the DB rejects unknown kinds and GNSS events."""
    with store.connect() as db:
        db.execute("INSERT INTO v1_runs(run_id,device_id,vehicle_id) VALUES (%s,%s,%s)",
                   (run := str(uuid4()), env["device"], env["vehicle"]))
    for kind, source, seq, prof in (("observation", "gps", 0, env["gnss"]),
                                    ("observation", "agent", 0, env["gnss"]),
                                    ("event", "gnss", None, None)):
        with pytest.raises(psycopg.errors.CheckViolation):
            with store.connect() as db:
                seg = str(uuid4())
                db.execute("INSERT INTO v1_segments(segment_id,run_id) VALUES (%s,%s)", (seg, run))
                db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,
                    segment_id,kind,sequence,captured_at,source_kind,profile_revision_id,
                    content_hash,payload,ingest_seq) VALUES
                    (%s,%s,%s,%s,%s,%s,%s,now(),%s,%s,%s,'{}'::jsonb,-1)""",
                    (str(uuid4()), env["device"], env["vehicle"], run, seg, kind, seq,
                     source, prof, "0" * 64))


def test_0004_upgrades_populated_0003_schema_without_rewriting_rows(monkeypatch):
    """Upgrade a disposable schema holding legacy ECU rows from 0003 to head."""
    from alembic import command
    from product_v1.migrate import config
    base = os.environ["DATABASE_URL"]
    schema = "mig_" + uuid4().hex[:12]
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    sep = "&" if "?" in base else "?"
    url = f"{base}{sep}options=-csearch_path%3D{schema}"
    monkeypatch.setenv("DATABASE_URL", url)
    try:
        command.upgrade(config(), "0003_commands")
        v, d, p, r, s, rec = (str(uuid4()) for _ in range(6))
        with psycopg.connect(url) as db:
            db.execute("INSERT INTO v1_vehicles VALUES (%s,'legacy')", (v,))
            db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                       (d, v, "a" * 64))
            db.execute("""INSERT INTO v1_profile_revisions(profile_revision_id,device_id,vehicle_id,
                payload,content_hash) VALUES (%s,%s,%s,'{}'::jsonb,%s)""", (p, d, v, "b" * 64))
            db.execute("INSERT INTO v1_runs(run_id,device_id,vehicle_id) VALUES (%s,%s,%s)", (r, d, v))
            db.execute("INSERT INTO v1_segments VALUES (%s,%s,%s)", (s, r, p))
            db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,
                kind,sequence,captured_at,source_kind,profile_revision_id,content_hash,payload,
                ingest_seq) VALUES (%s,%s,%s,%s,%s,'observation',0,now(),'ecu',%s,%s,
                '{"values":[]}'::jsonb,1)""", (rec, d, v, r, s, p, "c" * 64))
            before = db.execute("SELECT * FROM v1_records").fetchall()
        command.upgrade(config(), "head")
        with psycopg.connect(url) as db:
            assert db.execute("SELECT version_num FROM v1_alembic_version").fetchone()[0] \
                == "0004_gnss_imu"
            assert db.execute("SELECT * FROM v1_records").fetchall() == before
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
