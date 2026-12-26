#!/usr/bin/env python3
"""Build an ISOLATED synthetic PostgreSQL database for the Web Console.

Everything here is fictional: vehicles, devices, runs, values and GNSS tracks are
generated deterministically. Never point this tool at a production database:
``create`` refuses database names that do not start with ``rlweb_``.

Usage
  python tools/synthdb.py create --admin-url postgresql://admin:pw@127.0.0.1:5432/postgres \
      --db rlweb_dev --web-password-env WEB_DB_PASSWORD [--bulk-hours 0]
  python tools/synthdb.py drop   --admin-url ... --db rlweb_dev

``create`` = CREATE DATABASE, load contract/server_schema.sql, apply contract/romlogger_web_role.sql, set the web role's
password from the named environment variable, then insert the synthetic scenario.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "contract" / "server_schema.sql"
ROLE_SQL = ROOT / "contract" / "romlogger_web_role.sql"
JST = timezone(timedelta(hours=9))
NS = uuid.UUID("6b1f0b8e-7d4b-4c55-9b3a-2a7f3d0e0c01")   # fixture namespace (fictional)


def uid(*parts) -> uuid.UUID:
    return uuid.uuid5(NS, "/".join(str(p) for p in parts))


ECU_PARAMS = [
    ("P8", "Engine Speed", "rpm"), ("P9", "Vehicle Speed", "km/h"),
    ("P13", "Throttle Opening Angle", "%"), ("P25", "Manifold Relative Pressure", "kPa"),
    ("P2", "Coolant Temperature", "C"), ("P11", "Intake Air Temperature", "C"),
    ("P58", "A/F Sensor #1", "Lambda"), ("P3", "A/F Correction #1", "%"),
    ("P4", "A/F Learning #1", "%"), ("E1", "IAM (4-byte)*", "multiplier"),
    ("E2", "Feedback Knock Correction (4-byte)*", "degrees"),
    ("E3", "Fine Learning Knock Correction (4-byte)*", "degrees"),
]
GNSS_PARAMS = [("gnss.latitude", "GNSS latitude", "deg"), ("gnss.longitude", "GNSS longitude", "deg"),
               ("gnss.altitude", "GNSS altitude", "m"), ("gnss.speed", "GNSS speed", "m/s"),
               ("gnss.bearing", "GNSS bearing", "deg"),
               ("gnss.horizontal_accuracy", "GNSS horizontal accuracy", "m")]
IMU_PARAMS = [(f"imu.accel_{a}", f"IMU accel {a} (device frame)", "m/s^2") for a in "xyz"] + \
             [(f"imu.gyro_{a}", f"IMU gyro {a} (device frame)", "rad/s") for a in "xyz"]

# Fictional track centre (synthetic; not anyone's real location history).
CENTRE = (35.3000, 138.7000)


class Writer:
    def __init__(self):
        self.records, self.values = [], []
        self.by_record: dict = {}
        self.seq: dict = {}

    def rec(self, vid, did, run, seg, kind, seqno, t, src, sensor, prid, payload, recv):
        rid = uid("rec", run, kind, sensor, seqno if seqno is not None else t.isoformat())
        n = self.seq[vid] = self.seq.get(vid, 0) + 1
        self.records.append((rid, did, vid, run, seg, kind, seqno, t, src, prid,
                             hashlib.sha256(str(rid).encode()).hexdigest(),
                             json.dumps(payload), n, recv, sensor))
        return rid

    def val(self, rid, pid, v):
        self.values.append((rid, pid, float(v)))
        self.by_record.setdefault(rid, []).append({"parameter_id": pid, "value": float(v)})


def with_values(row, by_record) -> str:
    """The stored payload of a record. As on the Server, an observation carries its own values."""
    if row[5] != "observation":
        return row[11]
    return json.dumps({**json.loads(row[11]), "values": by_record.get(row[0], [])})


def drive(w: Writer, rng, vid, did, run, start, minutes, src_ecu, src_dev, prof, *, ecu_hz=4,
          gnss_hz=1, imu_hz=5, gnss=True, imu=True, gnss_gap=None, missing_p58_every=10,
          upload_delay=None, phase=0.0, marker_events=True, marker_src=None, coordless_gnss=(),
          knock_at=None):
    """One drive: ECU / GNSS / IMU observations with independent clocks.

    marker_src: source_kind of event/gap records (default: the ECU source). The Android
    agent sends every event/gap with source_kind='agent', real or synthetic run alike.
    coordless_gnss: GNSS sample indexes reported without a latitude/longitude pair
    (speed/altitude only), as the wire contract allows.
    knock_at: seconds after the start of strong knock corrections followed by a fall of IAM."""
    msrc = marker_src or src_ecu
    seg = {k: uid("seg", run, k) for k in ("ecu", "gnss", "imu")}
    total = minutes * 60.0

    def speed(ts):   # m/s, smooth and non-negative, stops at both ends
        ramp = min(1.0, ts / 60.0, (total - ts) / 60.0)
        return max(0.0, ramp * (16 + 9 * math.sin(ts / 75.0 + phase) + 4 * math.sin(ts / 17.0)))

    def recv(t, ts):
        if upload_delay and ts > total * 0.5:
            return t + upload_delay        # spooled part uploaded later
        return t + timedelta(milliseconds=300 + rng.randint(0, 1200))

    if marker_events:
        w.rec(vid, did, run, None, "event", None, start, msrc, None, None,
              {"event_type": "logger_started", "data": {}}, recv(start, 0))
    # ECU
    n = int(total * ecu_hz)
    coolant = 70.0
    for i in range(n):
        ts = i / ecu_hz
        t = start + timedelta(seconds=ts)
        v = speed(ts)
        accel = speed(ts + 1) - v
        thr = max(0.0, min(85.0, 12 + accel * 30 + v * 1.2 + rng.gauss(0, 1.5)))
        rpm = 800 + v * 115 + max(0.0, accel) * 400 + rng.gauss(0, 25)
        boost = -65 + thr * 1.6 + rng.gauss(0, 2)
        coolant = min(88.0, coolant + 0.004)
        rid = w.rec(vid, did, run, seg["ecu"], "observation", i, t, src_ecu, None, prof["ecu"],
                    {"fixture": "synthetic"}, recv(t, ts))
        load_hi = boost > 40
        vals = {"P8": rpm, "P9": v * 3.6, "P13": thr, "P25": boost if prof.get("psi") is None
                else boost * 0.145038, "P2": coolant, "P11": 18 + 4 * math.sin(ts / 300),
                "P58": (0.82 if load_hi else 1.0) + rng.gauss(0, 0.02),
                "P3": rng.gauss(0, 2.5), "P4": 2.34, "E1": 1.0,
                "E2": (-1.41 if load_hi and rng.random() < 0.15 else 0.0),
                "E3": (-1.05 if rpm > 3200 else 0.0)}
        if knock_at is not None:
            after = ts - knock_at
            if 0 <= after < 3 or 14 <= after < 15 or 18 <= after < 20:
                vals["E2"] = -6.0 if 14 <= after < 15 else -8.0
            if after >= 16:
                vals["E1"] = 0.5 if after < 40 else 0.5625
        if missing_p58_every and i % missing_p58_every == 7:
            del vals["P58"]                       # omitted = missing (never 0)
        for pid, val in vals.items():
            w.val(rid, pid, val)
    # GNSS (independent clock, slightly offset)
    if gnss:
        theta, lat0, lon0 = 0.0, CENTRE[0] + phase * 0.01, CENTRE[1]
        m_lat, m_lon = 111_320.0, 111_320.0 * math.cos(math.radians(lat0))
        n = int(total * gnss_hz)
        for i in range(n):
            ts = i / gnss_hz + 0.37
            t = start + timedelta(seconds=ts)
            v = speed(ts)
            theta += v / gnss_hz / 1200.0
            if gnss_gap and gnss_gap[0] <= ts < gnss_gap[1]:
                continue                           # receiver gave no fix
            lat = lat0 + (900 * math.sin(theta)) / m_lat
            lon = lon0 + (1500 * (1 - math.cos(theta))) / m_lon
            rid = w.rec(vid, did, run, seg["gnss"], "observation", 1_000_000 + i, t, src_dev, "gnss",
                        prof["gnss"], {"fixture": "synthetic"}, recv(t, ts))
            vals = [("gnss.latitude", lat), ("gnss.longitude", lon),
                    ("gnss.altitude", 420 + 15 * math.sin(theta)), ("gnss.speed", v),
                    ("gnss.bearing", (math.degrees(theta) + 90) % 360),
                    ("gnss.horizontal_accuracy", 3.5 + abs(rng.gauss(0, 1.2)))]
            if i in coordless_gnss:      # explicit missing coordinates (omitted, never 0)
                vals = [x for x in vals if x[0] in ("gnss.altitude", "gnss.speed")]
            for pid, val in vals:
                w.val(rid, pid, val)
        if gnss_gap:
            gt = start + timedelta(seconds=gnss_gap[0])
            w.rec(vid, did, run, None, "gap", None, gt, msrc, None, None,
                  {"event_type": "gnss_unavailable", "data": {"seconds": gnss_gap[1] - gnss_gap[0]}},
                  recv(gt, gnss_gap[0]))
    # IMU (phone body frame, raw, gravity included)
    if imu:
        n = int(total * imu_hz)
        for i in range(n):
            ts = i / imu_hz + 0.11
            t = start + timedelta(seconds=ts)
            a = (speed(ts + 0.5) - speed(ts - 0.5))
            rid = w.rec(vid, did, run, seg["imu"], "observation", 2_000_000 + i, t, src_dev, "imu", prof["imu"],
                        {"fixture": "synthetic"}, recv(t, ts))
            for pid, val in (("imu.accel_x", 0.3 * a + rng.gauss(0, 0.15)),
                             ("imu.accel_y", 9.6 + rng.gauss(0, 0.1)),
                             ("imu.accel_z", 1.2 * a + rng.gauss(0, 0.2)),
                             ("imu.gyro_x", rng.gauss(0, 0.01)), ("imu.gyro_y", rng.gauss(0, 0.02)),
                             ("imu.gyro_z", rng.gauss(0, 0.01))):
                w.val(rid, pid, val)
    return seg


def scenario(bulk_hours: float = 0.0, history_days: int = 0) -> dict:
    rng = random.Random(20261220)
    w = Writer()
    va, vb = uid("vehicle", "A"), uid("vehicle", "B")
    a1, a0, b1 = uid("device", "A1"), uid("device", "A0"), uid("device", "B1")
    vehicles = [(va, "合成車両A（架空）"), (vb, "合成車両B（架空）")]
    devices = [(a0, va, datetime(2026, 11, 1, tzinfo=timezone.utc)),
               (a1, va, None), (b1, vb, None)]

    def prof_rows(vid, did, key, kind, params, psi=False):
        prid = uid("profile", vid, key)
        ps = [{"parameter_id": p, "name": n, "unit": ("psi" if psi and p == "P25" else u)}
              for p, n, u in params]
        payload = {"profile_revision_id": str(prid), "device_id": str(did), "vehicle_id": str(vid),
                   "parameters": ps}
        if kind != "ecu":
            payload["sensor_kind"] = kind
        return prid, payload

    profiles, segments, runs = [], [], []
    pa = {}
    for key, kind, params, psi in (("ecu", "ecu", ECU_PARAMS, False), ("ecu_psi", "ecu", ECU_PARAMS, True),
                                   ("gnss", "gnss", GNSS_PARAMS, False), ("imu", "imu", IMU_PARAMS, False)):
        prid, payload = prof_rows(va, a1, key, kind, params, psi)
        profiles.append((prid, a1, va, payload))
        pa[key] = prid
    pb_prid, pb_payload = prof_rows(vb, b1, "ecu", "ecu", ECU_PARAMS[:6])
    profiles.append((pb_prid, b1, vb, pb_payload))
    prof_a = {"ecu": pa["ecu"], "gnss": pa["gnss"], "imu": pa["imu"]}
    prof_a_psi = {"ecu": pa["ecu_psi"], "gnss": pa["gnss"], "imu": pa["imu"], "psi": True}

    def add_run(name, vid, did, start, minutes, src, prof, **kw):
        run = uid("run", name)
        runs.append((run, did, vid))
        seg = drive(w, rng, vid, did, run, start, minutes, src[0], src[1], prof, **kw)
        for k, sid in seg.items():
            if k in prof and (k == "ecu" or kw.get(k, True)):
                segments.append((sid, run, prof[k]))
        return run

    real, synth = ("ecu", "device_sensor"), ("synthetic", "synthetic")
    add_run("A-1210-morning", va, a1, datetime(2026, 12, 10, 9, 0, tzinfo=JST), 30, real, prof_a,
            gnss_gap=(720, 780))
    add_run("A-1210-midnight", va, a1, datetime(2026, 12, 10, 23, 40, tzinfo=JST), 40, real, prof_a,
            ecu_hz=2, imu_hz=2, upload_delay=timedelta(hours=2), phase=1.3)
    # Android wire: synthetic observations + event/gap with source_kind='agent'
    add_run("A-1212-synthetic", va, a1, datetime(2026, 12, 12, 10, 0, tzinfo=JST), 30, synth, prof_a,
            ecu_hz=2, imu=False, phase=2.1, marker_src="agent", gnss_gap=(600, 630))
    add_run("A-1212-real-overlap", va, a1, datetime(2026, 12, 12, 10, 10, tzinfo=JST), 30, real,
            prof_a_psi, ecu_hz=2, imu=False, phase=0.7, knock_at=600)
    add_run("A-1215-synthetic-only", va, a1, datetime(2026, 12, 15, 8, 0, tzinfo=JST), 5, synth,
            prof_a, ecu_hz=2, imu=False, gnss=False, marker_events=False)
    # one run with both synthetic and real observations: its agent markers are 'unknown'.
    # GNSS samples 30 and 60 carry no coordinates (speed/altitude only).
    add_run("A-1216-mixed-agent", va, a1, datetime(2026, 12, 16, 7, 0, tzinfo=JST), 3,
            ("synthetic", "device_sensor"), prof_a, ecu_hz=1, imu=False, phase=0.4,
            marker_src="agent", coordless_gnss=(30, 60), gnss_gap=(100, 110))
    add_run("B-1214", vb, b1, datetime(2026, 12, 14, 13, 0, tzinfo=JST), 10, real,
            {"ecu": pb_prid}, ecu_hz=2, gnss=False, imu=False, missing_p58_every=0)
    if bulk_hours > 0:
        add_run("A-bulk", va, a1, datetime(2026, 11, 20, 8, 0, tzinfo=JST), int(bulk_hours * 60), real,
                prof_a, ecu_hz=8, imu_hz=20, gnss_hz=1)
    for d in range(history_days):   # performance: one 1 h drive per day before the scenario
        add_run(f"A-history-{d}", va, a1, datetime(2026, 11, 30, 18, 0, tzinfo=JST) - timedelta(days=d), 60,
                real, prof_a, ecu_hz=8, imu_hz=10, gnss_hz=1, phase=d * 0.1)
    caps_snapshot = uid("cap", "A")
    caps = [(caps_snapshot, p, n, u, "verified_readable" if p.startswith("P") else "possibly_supported")
            for p, n, u in ECU_PARAMS]
    status = (a1, va, datetime(2026, 12, 15, 0, 5, tzinfo=timezone.utc),
              json.dumps({"logger_state": "stopped", "agent_version": "synthetic-fixture"}))
    return {"vehicles": vehicles, "devices": devices, "profiles": profiles, "runs": runs,
            "segments": segments, "w": w, "caps_snapshot": (caps_snapshot, a1, va), "caps": caps,
            "status": status, "ids": {"vehicle_a": va, "vehicle_b": vb}}


def summarize(db) -> None:
    """Fill the tables that the Server keeps at ingest and the Web Console reads."""
    db.execute("""INSERT INTO v1_segment_summary(segment_id,source_kind,sensor_kind,vehicle_id,run_id,
                    n,first_at,last_at,first_received,last_received)
                  SELECT segment_id, source_kind, COALESCE(sensor_kind,'ecu'), vehicle_id, run_id,
                    count(*), min(captured_at), max(captured_at), min(received_at), max(received_at)
                  FROM v1_records r WHERE kind='observation' AND NOT EXISTS (
                    SELECT 1 FROM v1_segment_summary s WHERE s.segment_id=r.segment_id)
                  GROUP BY 1,2,3,4,5""")


def seed(url: str, bulk_hours: float = 0.0, history_days: int = 0) -> dict:
    sc = scenario(bulk_hours, history_days)
    w = sc["w"]
    with psycopg.connect(url) as db:
        db.execute("SET search_path = public")
        for vid, name in sc["vehicles"]:
            db.execute("INSERT INTO v1_vehicles(vehicle_id, display_name) VALUES (%s,%s)", (vid, name))
            db.execute("INSERT INTO v1_ingest_clock(vehicle_id, last_seq) VALUES (%s,%s)",
                       (vid, w.seq.get(vid, 0)))
        for did, vid, revoked in sc["devices"]:
            db.execute("""INSERT INTO v1_devices(device_id, vehicle_id, token_sha256, revoked_at, display_name)
                          VALUES (%s,%s,%s,%s,%s)""",
                       (did, vid, hashlib.sha256(b"fixture-secret-" + str(did).encode()).hexdigest(), revoked,
                        None if revoked else "Test phone"))
        for prid, did, vid, payload in sc["profiles"]:
            db.execute("""INSERT INTO v1_profile_revisions(profile_revision_id, device_id, vehicle_id,
                          payload, content_hash) VALUES (%s,%s,%s,%s,%s)""",
                       (prid, did, vid, json.dumps(payload),
                        hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()))
        for run, did, vid in sc["runs"]:
            db.execute("INSERT INTO v1_runs(run_id, device_id, vehicle_id) VALUES (%s,%s,%s)", (run, did, vid))
        for sid, run, prid in sc["segments"]:
            db.execute("INSERT INTO v1_segments(segment_id, run_id, profile_revision_id) VALUES (%s,%s,%s)",
                       (sid, run, prid))
        with db.cursor().copy("""COPY v1_records(record_id, device_id, vehicle_id, run_id, segment_id,
                kind, sequence, captured_at, source_kind, profile_revision_id, content_hash, payload,
                ingest_seq, received_at, sensor_kind) FROM STDIN""") as cp:
            for row in w.records:
                cp.write_row(row[:11] + (with_values(row, w.by_record),) + row[12:])
        with db.cursor().copy("COPY v1_values(record_id, parameter_id, value) FROM STDIN") as cp:
            for row in w.values:
                cp.write_row(row)
        db.execute("""INSERT INTO v1_value_buckets(segment_id,parameter_id,synthetic,bucket_start,vehicle_id,run_id,
              profile_revision_id,n,total,lo,hi,first_at,last_at)
            SELECT r.segment_id, v.parameter_id, r.source_kind='synthetic',
              date_bin('10 seconds', r.captured_at, 'epoch'), r.vehicle_id, r.run_id, r.profile_revision_id,
              count(*), sum(v.value), min(v.value), max(v.value), min(r.captured_at), max(r.captured_at)
            FROM v1_records r JOIN v1_values v USING (record_id) WHERE r.kind='observation'
            GROUP BY 1,2,3,4,5,6,7""")
        sid, did, vid = sc["caps_snapshot"]
        db.execute("""INSERT INTO v1_capability_snapshots(snapshot_id, device_id, vehicle_id, logger_version,
                      definition_fingerprint, observed_at, content_hash, payload)
                      VALUES (%s,%s,%s,'synthetic','synthetic', '2026-12-01T00:00:00Z', %s, '{}')""",
                   (sid, did, vid, "0" * 64))
        for row in sc["caps"]:
            db.execute("""INSERT INTO v1_capability_parameters(snapshot_id, parameter_id, name, unit,
                          availability) VALUES (%s,%s,%s,%s,%s)""", row)
        db.execute("""INSERT INTO v1_device_status(device_id, vehicle_id, reported_at, state)
                      VALUES (%s,%s,%s,%s)""", sc["status"])
        summarize(db)
        db.execute("ANALYZE")
    return {"records": len(w.records), "values": len(w.values),
            "ids": {k: str(v) for k, v in sc["ids"].items()}}


def _check_name(name: str) -> None:
    if not re.fullmatch(r"rlweb_[a-z0-9_]{1,40}", name):
        sys.exit("refusing: database name must match rlweb_[a-z0-9_]+ (isolated test DBs only)")


def _with_db(admin_url: str, db: str) -> str:
    return psycopg.conninfo.make_conninfo(admin_url, dbname=db)


def load_schema(url: str) -> None:
    text = SCHEMA.read_text(encoding="utf-8")
    with psycopg.connect(url, autocommit=True) as db:
        db.execute(text)
    with psycopg.connect(url, autocommit=True) as db:
        db.execute(ROLE_SQL.read_text(encoding="utf-8"))


def set_web_password(url: str, password: str) -> None:
    """romlogger_web is a CLUSTER-wide role. Refuse to change its password when a
    database outside rlweb_* explicitly grants it access (= a non-test deployment)."""
    if len(password) < 16:
        sys.exit("web role password must be at least 16 characters")
    with psycopg.connect(url, autocommit=True) as db:
        foreign = db.execute(r"""SELECT datname FROM pg_database
            WHERE datname NOT LIKE 'rlweb\_%' AND datacl::text LIKE '%romlogger_web=%'""").fetchall()
        if foreign:
            sys.exit("refusing: role romlogger_web is granted on a non-test database in this cluster; "
                     "use an isolated PostgreSQL cluster for synthetic data")
        db.execute(sql.SQL("ALTER ROLE romlogger_web PASSWORD {}").format(sql.Literal(password)))


def create(admin_url: str, name: str, password_env: str | None, bulk_hours: float,
           history_days: int = 0) -> dict:
    _check_name(name)
    with psycopg.connect(admin_url, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = _with_db(admin_url, name)
    load_schema(url)
    if password_env:
        pw = os.environ.get(password_env)
        if not pw:
            sys.exit(f"environment variable {password_env} is empty")
        set_web_password(url, pw)
    return seed(url, bulk_hours, history_days)


def drop(admin_url: str, name: str) -> None:
    _check_name(name)
    with psycopg.connect(admin_url, autocommit=True) as db:
        db.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def seed_existing(owner_url: str, confirm: str, bulk_hours: float = 0.0) -> dict:
    """Seed the fictional scenario into an EMPTY, already-migrated database of an
    isolated Lab cluster (W5: same DB as api-v1 / admin API). Refuses unless the
    database has no vehicles yet and --confirm-isolated names that database."""
    with psycopg.connect(owner_url) as db:
        name = db.execute("SELECT current_database() AS d").fetchone()[0]
        if confirm != name:
            sys.exit("refusing: --confirm-isolated must name the target database (isolated Lab only)")
        if db.execute("SELECT count(*) FROM v1_vehicles").fetchone()[0]:
            sys.exit("refusing: target database already has vehicles (never mix with other data)")
    return seed(owner_url, bulk_hours)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("create", "drop", "seed-existing"))
    ap.add_argument("--admin-url", required=True, help="seed-existing: owner URL of the migrated Lab DB")
    ap.add_argument("--db", help="create/drop: rlweb_* database name")
    ap.add_argument("--confirm-isolated", default="", help="seed-existing: repeat the target DB name")
    ap.add_argument("--web-password-env")
    ap.add_argument("--bulk-hours", type=float, default=0.0)
    ap.add_argument("--history-days", type=int, default=0, help="add one 1 h drive per day (performance)")
    a = ap.parse_args()
    if a.action == "seed-existing":
        print(json.dumps(seed_existing(a.admin_url, a.confirm_isolated, a.bulk_hours)))
    elif not a.db:
        sys.exit("--db is required")
    elif a.action == "create":
        print(json.dumps(create(a.admin_url, a.db, a.web_password_env, a.bulk_hours, a.history_days)))
    else:
        drop(a.admin_url, a.db)


if __name__ == "__main__":
    main()
