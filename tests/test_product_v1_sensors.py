"""#68 GNSS/IMU optional observations on real PostgreSQL 16 (synthetic only).

Coordinates in this file are deliberately fake points near 0°N 0°E (open
ocean). They are NOT vehicle locations. No real GNSS/IMU device, Android app
or vehicle is exercised here; "device_sensor" rows are synthetic fixtures that
only test the classification contract.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import uuid4
import hashlib
import os

import psycopg
from psycopg.types.json import Jsonb
import pytest
from fastapi.testclient import TestClient

from product_v1 import api, store

ROOT = "/api/agent/v1"
T0 = datetime(2026, 12, 19, 0, 0, 0, tzinfo=timezone.utc)

GNSS_PARAMS = [
    ("gnss.latitude", "deg"), ("gnss.longitude", "deg"), ("gnss.altitude", "m"),
    ("gnss.speed", "m/s"), ("gnss.bearing", "deg"),
    ("gnss.horizontal_accuracy", "m"), ("gnss.vertical_accuracy", "m"),
]
IMU_PARAMS = [
    ("imu.accel_x", "m/s^2"), ("imu.accel_y", "m/s^2"), ("imu.accel_z", "m/s^2"),
    ("imu.gyro_x", "rad/s"), ("imu.gyro_y", "rad/s"), ("imu.gyro_z", "rad/s"),
]


def make_device(display="synthetic #68 vehicle"):
    vehicle_id, device_id = uuid4(), uuid4()
    token = "ci_sensor_" + uuid4().hex + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle_id, display))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device_id, vehicle_id, hashlib.sha256(token.encode()).hexdigest()))
    return {"vehicle": str(vehicle_id), "device": str(device_id),
            "headers": {"Authorization": "Bearer " + token}}


@pytest.fixture
def env():
    store.require_schema()
    with TestClient(api.app) as client:
        a, b = make_device(), make_device("other synthetic vehicle")
        a["client"] = b["client"] = client
        yield a, b


def profile(dev, sensor_kind=None, params=(("P8", "rpm"),), ident=None):
    body = {"protocol_version": 1, "device_id": dev["device"], "vehicle_id": dev["vehicle"],
            "profile_revision_id": str(ident or uuid4()),
            "logger_definition_fingerprint": f"ci-{sensor_kind or 'legacy'}-v1",
            "parameters": [{"parameter_id": p, "name": p, "unit": u} for p, u in params]}
    if sensor_kind is not None:
        body["sensor_kind"] = sensor_kind
    return body


def register(dev, body):
    return dev["client"].put(f"{ROOT}/profile-revisions/{body['profile_revision_id']}",
                             json=body, headers=dev["headers"])


def obs(prof, seq, segment, values, source="synthetic", at=None, record_id=None):
    return {"kind": "observation", "record_id": str(record_id or uuid4()),
            "segment_id": str(segment), "sequence": seq,
            "captured_at": (at or T0).isoformat().replace("+00:00", "Z"),
            "source_kind": source, "profile_revision_id": prof["profile_revision_id"],
            "values": [{"parameter_id": k, "value": v} for k, v in values.items()]}


def batch(dev, run, records):
    return {"protocol_version": 1, "batch_id": str(uuid4()), "device_id": dev["device"],
            "vehicle_id": dev["vehicle"], "run_id": str(run), "records": records}


def post(dev, run, records):
    return dev["client"].post(f"{ROOT}/telemetry/batches", json=batch(dev, run, records),
                              headers=dev["headers"])


def gnss_fix(lat=0.5, lon=0.5, **extra):
    v = {"gnss.latitude": lat, "gnss.longitude": lon, "gnss.altitude": 12.5,
         "gnss.speed": 13.9, "gnss.bearing": 90.0, "gnss.horizontal_accuracy": 4.0}
    v.update(extra)
    return v


def imu_sample(i=0):
    return {"imu.accel_x": 0.1 * i, "imu.accel_y": -0.2, "imu.accel_z": 9.81,
            "imu.gyro_x": 0.01, "imu.gyro_y": 0.0, "imu.gyro_z": -0.03}


def stored(run):
    with store.connect() as db:
        return db.execute("""SELECT record_id,sequence,captured_at,source_kind,sensor_kind,
            segment_id,profile_revision_id,content_hash,payload,ingest_seq FROM v1_records
            WHERE run_id=%s AND kind='observation' ORDER BY sequence""", (run,)).fetchall()


def registered(dev):
    """ECU + GNSS + IMU profiles for one device; returns them."""
    ecu = profile(dev, params=(("P8", "rpm"), ("P13", "%")))
    gnss = profile(dev, "gnss", GNSS_PARAMS)
    imu = profile(dev, "imu", IMU_PARAMS)
    for body in (ecu, gnss, imu):
        assert register(dev, body).status_code == 201
    return ecu, gnss, imu


def test_legacy_profile_hash_and_ecu_ingest_unchanged(env):
    dev, _ = env
    legacy = profile(dev)
    assert register(dev, legacy).status_code == 201
    # The legacy Agent re-registers the same body: no sensor_kind key => same hash.
    again = register(dev, legacy)
    assert again.status_code == 200 and again.json()["status"] == "already_registered"
    with store.connect() as db:
        row = db.execute("SELECT payload,content_hash FROM v1_profile_revisions "
                         "WHERE profile_revision_id=%s", (legacy["profile_revision_id"],)).fetchone()
    assert "sensor_kind" not in row["payload"]
    assert row["content_hash"] == store.digest(legacy)
    run = uuid4()
    r = post(dev, run, [obs(legacy, 0, uuid4(), {"P8": 2800.0}, source="ecu")])
    assert r.status_code == 200 and r.json()["inserted_count"] == 1, r.text
    assert [(x["source_kind"], x["sensor_kind"]) for x in stored(run)] == [("ecu", "ecu")]
    # Explicit sensor_kind=ecu for the SAME id is different content => conflict.
    assert register(dev, dict(legacy, sensor_kind="ecu")).status_code == 409


def test_mixed_rates_late_arrival_missing_values_and_replay(env):
    dev, _ = env
    ecu, gnss, imu = registered(dev)
    run, s_ecu, s_gnss, s_imu = uuid4(), uuid4(), uuid4(), uuid4()
    records, seq = [], 0
    # 1 s window: IMU 50 Hz, ECU ~5 Hz, GNSS 1 Hz; one run-wide acquisition counter.
    for ms in range(0, 1000, 20):
        at = T0 + timedelta(milliseconds=ms + 3)
        records.append(obs(imu, seq, s_imu, imu_sample(ms), at=at)); seq += 1
        if ms % 200 == 0:
            at_e = T0 + timedelta(milliseconds=ms + 11)
            records.append(obs(ecu, seq, s_ecu, {"P8": 2000.0 + ms}, at=at_e)); seq += 1
        if ms == 500:
            # Fix without altitude/speed: missing values are omitted, not zero-filled.
            records.append(obs(gnss, seq, s_gnss,
                               {"gnss.latitude": 0.5, "gnss.longitude": 0.5,
                                "gnss.horizontal_accuracy": 25.0},
                               at=T0 + timedelta(milliseconds=517))); seq += 1
    assert len(records) == 50 + 5 + 1
    early, late = records[:30], records[30:]
    # Later acquisitions arrive first (spool catch-up), the older batch afterwards.
    r1 = post(dev, run, late)
    assert r1.status_code == 200 and r1.json()["inserted_count"] == len(late), r1.text
    r2 = post(dev, run, early)
    assert r2.status_code == 200 and r2.json()["inserted_count"] == len(early), r2.text
    # Lost-ACK replay of both batches: all duplicates, nothing rewritten.
    before = {str(r["record_id"]): r["content_hash"] for r in stored(run)}
    rep = post(dev, run, early[:5] + late[:5])
    assert rep.json()["duplicate_count"] == 10 and rep.json()["inserted_count"] == 0
    rows = stored(run)
    assert {str(r["record_id"]): r["content_hash"] for r in rows} == before
    assert [r["sequence"] for r in rows] == list(range(len(records)))
    kinds = [r["sensor_kind"] for r in rows]
    assert kinds.count("imu") == 50 and kinds.count("ecu") == 5 and kinds.count("gnss") == 1
    # Each sensor keeps its own segment/profile and exact acquisition time (no alignment).
    for r, sent in zip(rows, records):
        assert r["captured_at"] == datetime.fromisoformat(sent["captured_at"].replace("Z", "+00:00"))
        assert str(r["segment_id"]) == sent["segment_id"]
        assert r["payload"]["values"] == sent["values"]
    gnss_row = next(r for r in rows if r["sensor_kind"] == "gnss")
    assert {v["parameter_id"] for v in gnss_row["payload"]["values"]} == {
        "gnss.latitude", "gnss.longitude", "gnss.horizontal_accuracy"}
    # Arrival order (ingest_seq) differs from acquisition order and both are kept.
    assert min(r["ingest_seq"] for r in rows if r["sequence"] >= 30) < \
        min(r["ingest_seq"] for r in rows if r["sequence"] < 30)
    # Diagnostic readback exposes sensor kind, provenance and segment.
    recent = dev["client"].get(f"{ROOT}/telemetry/recent?limit=500", headers=dev["headers"]).json()
    mine = [x for x in recent["rows"] if x["run_id"] == str(run)]
    assert {x["sensor_kind"] for x in mine} == {"ecu", "gnss", "imu"}
    assert all(x["source_kind"] == "synthetic" for x in mine)
    with store.connect() as db:
        values = db.execute("""SELECT count(*) AS n FROM v1_values v JOIN v1_records r
            USING(record_id) WHERE r.run_id=%s AND r.sensor_kind='imu'""", (run,)).fetchone()
    assert values["n"] == 50 * 6


def test_real_device_sensor_provenance_and_no_disguise(env):
    dev, _ = env
    ecu, gnss, imu = registered(dev)
    run = uuid4()
    ok = post(dev, run, [obs(gnss, 0, uuid4(), gnss_fix(), source="device_sensor"),
                         obs(imu, 1, uuid4(), imu_sample(), source="device_sensor")])
    assert ok.status_code == 200, ok.text
    assert {(r["sensor_kind"], r["source_kind"]) for r in stored(run)} == {
        ("gnss", "device_sensor"), ("imu", "device_sensor")}
    for prof, source, values in ((gnss, "ecu", gnss_fix()), (imu, "ecu", imu_sample()),
                                 (ecu, "device_sensor", {"P8": 1.0})):
        bad = post(dev, uuid4(), [obs(prof, 0, uuid4(), values, source=source)])
        assert bad.status_code == 422, bad.text
        assert bad.json()["error"]["code"] == "SOURCE_KIND_MISMATCH"
    event = {"kind": "event", "record_id": str(uuid4()), "captured_at": "2026-12-19T00:00:00Z",
             "source_kind": "device_sensor", "event_type": "gnss_fix_lost", "data": {}}
    assert post(dev, uuid4(), [event]).status_code == 422
    # Database constraint is the last line: GNSS can never be stored as ECU.
    seg = uuid4()
    with pytest.raises(psycopg.errors.CheckViolation):
        with store.connect() as db:
            db.execute("""INSERT INTO v1_segments(segment_id,run_id,profile_revision_id)
                VALUES (%s,%s,%s)""", (seg, run, gnss["profile_revision_id"]))
            db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,
                kind,sequence,captured_at,source_kind,profile_revision_id,content_hash,payload,
                ingest_seq,sensor_kind) VALUES (%s,%s,%s,%s,%s,'observation',99,now(),'ecu',%s,
                repeat('0',64),'{}',999999,'gnss')""",
                       (uuid4(), dev["device"], dev["vehicle"], run, seg,
                        gnss["profile_revision_id"]))


def test_definition_and_unit_validation(env):
    dev, _ = env
    cases = [
        (profile(dev, "gnss", (("gnss.latitude", "rad"),)), "SENSOR_UNIT_MISMATCH"),
        (profile(dev, "imu", (("imu.accel_x", "g"),)), "SENSOR_UNIT_MISMATCH"),
        (profile(dev, "gnss", (("P8", "rpm"),)), "UNKNOWN_SENSOR_PARAMETER"),
        (profile(dev, "imu", (("gnss.latitude", "deg"),)), "UNKNOWN_SENSOR_PARAMETER"),
        (profile(dev, params=(("gnss.latitude", "deg"),)), "RESERVED_PARAMETER_ID"),
        (profile(dev, "ecu", (("imu.gyro_z", "rad/s"),)), "RESERVED_PARAMETER_ID"),
    ]
    for body, code in cases:
        r = register(dev, body)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, (body, r.text)
    bad_kind = profile(dev, "lidar", (("x", "m"),))
    assert register(dev, bad_kind).status_code == 422
    # An observation may not reference a parameter outside its own profile.
    _, gnss, imu = registered(dev)
    r = post(dev, uuid4(), [obs(gnss, 0, uuid4(), {"imu.accel_x": 1.0})])
    assert r.status_code == 422 and r.json()["error"]["code"] == "PARAMETER_MISMATCH"


@pytest.mark.parametrize("values,code", [
    (gnss_fix(lat=90.0001), "VALUE_OUT_OF_RANGE"),
    (gnss_fix(lat=-91.0), "VALUE_OUT_OF_RANGE"),
    (gnss_fix(lon=180.5), "VALUE_OUT_OF_RANGE"),
    (gnss_fix(lon=-181.0), "VALUE_OUT_OF_RANGE"),
    ({**gnss_fix(), "gnss.speed": -0.1}, "VALUE_OUT_OF_RANGE"),
    ({**gnss_fix(), "gnss.bearing": 360.0}, "VALUE_OUT_OF_RANGE"),
    ({**gnss_fix(), "gnss.horizontal_accuracy": -1.0}, "VALUE_OUT_OF_RANGE"),
    ({"gnss.latitude": 0.5, "gnss.speed": 3.0}, "INCOMPLETE_POSITION"),
    ({"gnss.longitude": 0.5}, "INCOMPLETE_POSITION"),
])
def test_invalid_gnss_values_reject_whole_batch_without_echoing_location(env, values, code):
    dev, _ = env
    ecu, gnss, _ = registered(dev)
    run = uuid4()
    good = obs(ecu, 0, uuid4(), {"P8": 3000.0})
    r = post(dev, run, [good, obs(gnss, 1, uuid4(), values)])
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == code
    text = r.text
    for v in values.values():
        if abs(v) >= 3:  # don't false-match short numbers inside UUIDs
            assert repr(v) not in text
    assert stored(run) == [], "a valid ECU record in a rejected batch must roll back"


@pytest.mark.parametrize("bad", ["NaN", "Infinity", True, "0.5", None])
def test_non_finite_or_non_numeric_sensor_values_rejected(env, bad):
    dev, _ = env
    _, gnss, imu = registered(dev)
    record = obs(imu, 0, uuid4(), imu_sample())
    record["values"][0]["value"] = bad
    r = post(dev, uuid4(), [record])
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "INVALID_REQUEST"


def test_boundaries_accepted(env):
    dev, _ = env
    _, gnss, _ = registered(dev)
    run = uuid4()
    edges = [gnss_fix(lat=90.0, lon=180.0), gnss_fix(lat=-90.0, lon=-180.0),
             {**gnss_fix(), "gnss.bearing": 0.0, "gnss.speed": 0.0,
              "gnss.altitude": -30.0, "gnss.vertical_accuracy": 0.0}]
    r = post(dev, run, [obs(gnss, i, uuid4(), v) for i, v in enumerate(edges)])
    assert r.status_code == 200 and r.json()["inserted_count"] == 3, r.text


def test_other_device_cannot_use_or_read_sensor_data(env):
    a, b = env
    _, gnss, _ = registered(a)
    run = uuid4()
    assert post(a, run, [obs(gnss, 0, uuid4(), gnss_fix(lat=1.25, lon=1.25))]).status_code == 200
    # Device B (other vehicle) referencing A's GNSS profile: rejected, nothing stored.
    stolen = post(b, uuid4(), [obs(gnss, 0, uuid4(), gnss_fix())])
    assert stolen.status_code == 409 and stolen.json()["error"]["code"] == "PROFILE_SCOPE"
    # B appending to A's run is rejected.
    own = profile(b, "gnss", GNSS_PARAMS)
    assert register(b, own).status_code == 201
    hijack = post(b, run, [obs(own, 1, uuid4(), gnss_fix())])
    assert hijack.status_code == 409 and hijack.json()["error"]["code"] == "RUN_CONFLICT"
    # B registering a profile for A's vehicle is a scope error.
    assert register(b, profile(a, "gnss", GNSS_PARAMS) | {"device_id": b["device"]}).status_code == 403
    # B's diagnostic readback never contains A's location rows.
    rows = b["client"].get(f"{ROOT}/telemetry/recent?limit=500", headers=b["headers"]).json()["rows"]
    assert all(r["run_id"] != str(run) for r in rows)
    unauth = a["client"].get(f"{ROOT}/telemetry/recent")
    assert unauth.status_code == 401
    assert len(stored(run)) == 1


def test_sequence_and_segment_invariants_hold_across_sensors(env):
    dev, _ = env
    ecu, gnss, imu = registered(dev)
    run, seg = uuid4(), uuid4()
    assert post(dev, run, [obs(gnss, 0, seg, gnss_fix())]).status_code == 200
    # The run-wide acquisition sequence is shared by all sensors in the run.
    clash = post(dev, run, [obs(imu, 0, uuid4(), imu_sample())])
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "SEQUENCE_CONFLICT"
    # A segment belongs to exactly one profile; IMU in the GNSS segment is rejected.
    mixed = post(dev, run, [obs(imu, 1, seg, imu_sample())])
    assert mixed.status_code == 409 and mixed.json()["error"]["code"] == "SEGMENT_PROFILE_CONFLICT"
    changed = obs(gnss, 0, seg, gnss_fix(lat=0.75))
    first = stored(run)[0]
    changed["record_id"] = str(first["record_id"])
    assert post(dev, run, [changed]).json()["error"]["code"] == "RECORD_ID_CONFLICT"
    assert stored(run)[0]["content_hash"] == first["content_hash"]


def test_gnss_imu_batch_limits_unchanged(env):
    dev, _ = env
    _, _, imu = registered(dev)
    run, seg = uuid4(), uuid4()
    too_many = [obs(imu, i, seg, imu_sample(i)) for i in range(129)]
    r = post(dev, run, too_many)
    assert r.status_code == 422, r.text
    assert post(dev, run, too_many[:128]).json()["inserted_count"] == 128


def test_migration_0004_preserves_legacy_rows_in_isolated_schema(monkeypatch):
    """Upgrade a populated 0003 schema to head inside a throwaway PG schema."""
    from alembic import command
    from product_v1.migrate import config

    base = os.environ["DATABASE_URL"]
    schema = "mig68_" + uuid4().hex[:12]
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    sep = "&" if "?" in base else "?"
    scoped = base + sep + "options=" + quote(f"-csearch_path={schema}")
    try:
        monkeypatch.setenv("DATABASE_URL", scoped)
        command.upgrade(config(), "0003_commands")
        v, d, p, run, seg, rid, eid = (uuid4() for _ in range(7))
        with psycopg.connect(scoped) as db:
            db.execute("INSERT INTO v1_vehicles VALUES (%s,'legacy')", (v,))
            db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) "
                       "VALUES (%s,%s,repeat('a',64))", (d, v))
            db.execute("INSERT INTO v1_profile_revisions(profile_revision_id,device_id,vehicle_id,"
                       "payload,content_hash) VALUES (%s,%s,%s,'{\"parameters\":[]}',repeat('b',64))",
                       (p, d, v))
            db.execute("INSERT INTO v1_runs(run_id,device_id,vehicle_id) VALUES (%s,%s,%s)", (run, d, v))
            db.execute("INSERT INTO v1_segments(segment_id,run_id,profile_revision_id) "
                       "VALUES (%s,%s,%s)", (seg, run, p))
            db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,kind,
                sequence,captured_at,source_kind,profile_revision_id,content_hash,payload,ingest_seq)
                VALUES (%s,%s,%s,%s,%s,'observation',0,now(),'ecu',%s,repeat('c',64),
                '{"values":[]}',1)""", (rid, d, v, run, seg, p))
            db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,kind,
                captured_at,source_kind,content_hash,payload,ingest_seq)
                VALUES (%s,%s,%s,%s,'event',now(),'agent',repeat('d',64),'{}',2)""",
                       (eid, d, v, run))
            before = db.execute("SELECT record_id,source_kind,content_hash,payload::text "
                                "FROM v1_records ORDER BY ingest_seq").fetchall()
        command.upgrade(config(), "head")
        command.upgrade(config(), "head")  # idempotent re-run
        with psycopg.connect(scoped) as db:
            after = db.execute("SELECT record_id,source_kind,content_hash,payload::text "
                               "FROM v1_records ORDER BY ingest_seq").fetchall()
            kinds = db.execute("SELECT sensor_kind FROM v1_records").fetchall()
            version = db.execute("SELECT version_num FROM v1_alembic_version").fetchone()[0]
            legacy_poc = db.execute(f"SELECT to_regclass('{schema}.samples')").fetchone()[0]
        assert before == after
        assert kinds == [(None,), (None,)]  # no existing row rewritten
        assert version == "0018_vehicle_device_admin"
        assert legacy_poc is None
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def test_migration_0014_fills_latest_values_from_existing_records(monkeypatch):
    from alembic import command
    from product_v1.migrate import config

    base = os.environ["DATABASE_URL"]
    schema = "mig14_" + uuid4().hex[:12]
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    scoped = base + ("&" if "?" in base else "?") + "options=" + quote(f"-csearch_path={schema}")
    try:
        monkeypatch.setenv("DATABASE_URL", scoped)
        command.upgrade(config(), "0013_recording_requests")
        v, d, p, run, seg = (uuid4() for _ in range(5))
        # (seconds, source, ingest_seq, parameters); captured order differs from received order
        rows = [(1, "ecu", 1, "ab"), (9, "ecu", 2, "a"), (5, "ecu", 3, "a"), (9, "ecu", 4, "a"),
                (30, "synthetic", 5, "ac")]
        ids = [uuid4() for _ in rows]
        with psycopg.connect(scoped) as db:
            db.execute("INSERT INTO v1_vehicles VALUES (%s,'old')", (v,))
            db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) "
                       "VALUES (%s,%s,repeat('a',64))", (d, v))
            db.execute("INSERT INTO v1_profile_revisions(profile_revision_id,device_id,vehicle_id,"
                       "payload,content_hash) VALUES (%s,%s,%s,'{}',repeat('b',64))", (p, d, v))
            db.execute("INSERT INTO v1_runs(run_id,device_id,vehicle_id) VALUES (%s,%s,%s)", (run, d, v))
            db.execute("INSERT INTO v1_segments(segment_id,run_id,profile_revision_id) "
                       "VALUES (%s,%s,%s)", (seg, run, p))
            for rid, (sec, source, seq, pids) in zip(ids, rows):
                db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,
                    kind,sequence,captured_at,source_kind,profile_revision_id,content_hash,payload,
                    ingest_seq) VALUES (%s,%s,%s,%s,%s,'observation',%s,to_timestamp(%s),%s,%s,
                    repeat('c',64),'{}',%s)""", (rid, d, v, run, seg, seq, sec, source, p, seq))
                for pid in pids:
                    db.execute("INSERT INTO v1_values VALUES (%s,%s,1)", (rid, pid))
        command.upgrade(config(), "head")
        with psycopg.connect(scoped) as db:
            got = db.execute("SELECT parameter_id,synthetic,record_id FROM v1_latest_values "
                             "WHERE vehicle_id=%s", (v,)).fetchall()
        assert set(got) == {("a", False, ids[3]), ("b", False, ids[0]),
                            ("a", True, ids[4]), ("c", True, ids[4])}
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _direct_observation(db, dev, run, prof_id, seq, source, sensor):
    seg = uuid4()
    db.execute("INSERT INTO v1_segments(segment_id,run_id,profile_revision_id) VALUES (%s,%s,%s)",
               (seg, run, prof_id))
    db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,
        kind,sequence,captured_at,source_kind,profile_revision_id,content_hash,payload,
        ingest_seq,sensor_kind) VALUES (%s,%s,%s,%s,%s,'observation',%s,now(),%s,%s,
        repeat('0',64),'{"values":[]}',%s,%s)""",
               (uuid4(), dev["device"], dev["vehicle"], run, seg, seq, source, prof_id,
                10**9 + uuid4().int % 10**9, sensor))


@pytest.mark.parametrize("source,sensor", [
    ("device_sensor", None),       # NULL IN (...) must not let the CHECK pass
    ("device_sensor", "ecu"),
    ("ecu", "gnss"), ("ecu", "imu"),
    ("synthetic", "lidar"),
    ("agent", None),               # agent is never an observation source
])
def test_db_check_rejects_invalid_sensor_source_combinations(env, source, sensor):
    dev, _ = env
    ecu, _, _ = registered(dev)
    run = uuid4()
    assert post(dev, run, [obs(ecu, 0, uuid4(), {"P8": 1.0})]).status_code == 200
    with pytest.raises(psycopg.errors.CheckViolation):
        with store.connect() as db:
            _direct_observation(db, dev, run, ecu["profile_revision_id"], 7, source, sensor)


@pytest.mark.parametrize("source", ["ecu", "synthetic"])
def test_db_check_keeps_pre_0004_null_sensor_rows_valid(env, source):
    dev, _ = env
    ecu, _, _ = registered(dev)
    run = uuid4()
    assert post(dev, run, [obs(ecu, 0, uuid4(), {"P8": 1.0})]).status_code == 200
    with store.connect() as db:
        _direct_observation(db, dev, run, ecu["profile_revision_id"], 8, source, None)
    recent = dev["client"].get(f"{ROOT}/telemetry/recent?limit=500", headers=dev["headers"]).json()
    legacy = [r for r in recent["rows"] if r["run_id"] == str(run) and r["sequence"] == 8]
    assert legacy and legacy[0]["sensor_kind"] == "ecu" and legacy[0]["source_kind"] == source


def test_pre_existing_profile_with_reserved_id_replays_idempotently(env):
    dev, _ = env
    legacy = profile(dev, params=(("gnss.latitude", "deg"), ("P8", "rpm")))
    # Simulate a revision stored by 0003 code, before gnss./imu. were reserved.
    with store.connect() as db:
        db.execute("""INSERT INTO v1_profile_revisions(profile_revision_id,device_id,vehicle_id,
            payload,content_hash) VALUES (%s,%s,%s,%s,%s)""",
                   (legacy["profile_revision_id"], dev["device"], dev["vehicle"],
                    Jsonb(legacy), store.digest(legacy)))
    replay = register(dev, legacy)
    assert replay.status_code == 200 and replay.json()["status"] == "already_registered", replay.text
    # Different content for the same ID, or a new ID, gets the new rules.
    changed = dict(legacy, logger_definition_fingerprint="changed")
    assert register(dev, changed).json()["error"]["code"] == "RESERVED_PARAMETER_ID"
    fresh = dict(legacy, profile_revision_id=str(uuid4()))
    assert register(dev, fresh).json()["error"]["code"] == "RESERVED_PARAMETER_ID"
