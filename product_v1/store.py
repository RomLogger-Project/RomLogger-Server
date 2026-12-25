"""Product v1 database operations. Never imports or alters the legacy PoC store."""
import hashlib
import json
import os
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import sensors

SCHEMA_VERSION = "0021_segment_summary"


class DomainError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        self.status, self.code, self.message = status, code, message
        self.details = details or {}
        super().__init__(message)


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def require_schema():
    """Read-only startup check. Migrations are a separate, explicit operation."""
    with connect() as db:
        try:
            row = db.execute(
                "SELECT version_num FROM v1_alembic_version"
            ).fetchone()
        except psycopg.errors.UndefinedTable as exc:
            raise RuntimeError(
                "Product v1 schema is not migrated; run python -m product_v1.migrate upgrade"
            ) from exc
    if row is None or row["version_num"] != SCHEMA_VERSION:
        raise RuntimeError(
            "Incompatible product-v1 schema version; migrate before starting the API"
        )


def normalized(obj) -> bytes:
    """Canonical logical value encoding; never includes transport batch_id."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(obj) -> str:
    return hashlib.sha256(normalized(obj)).hexdigest()


def register_profile(device: dict, payload: dict):
    vehicle, ident = device["vehicle_id"], payload["profile_revision_id"]
    if str(device["device_id"]) != payload["device_id"] or str(vehicle) != payload["vehicle_id"]:
        raise DomainError(403, "DEVICE_SCOPE", "Device or vehicle mismatch")
    params = payload["parameters"]
    names = [p["parameter_id"] for p in params]
    if len(names) != len(set(names)):
        raise DomainError(422, "DUPLICATE_PARAMETER", "Repeated parameter ID")
    problem = sensors.profile_problem(payload.get("sensor_kind", "ecu"), params)
    signature = digest(payload)
    with connect() as db:
        if problem:
            # Exact replay of a revision stored before the #68 rules (e.g. a legacy
            # ECU profile using a now-reserved gnss./imu. ID) stays idempotent.
            # Any new or different registration gets the new definition rules.
            old = db.execute("""SELECT device_id,vehicle_id,content_hash
                  FROM v1_profile_revisions WHERE profile_revision_id=%s""",(ident,)).fetchone()
            if not (old and old["content_hash"] == signature
                    and old["device_id"] == device["device_id"] and old["vehicle_id"] == vehicle):
                raise DomainError(422, problem[0], problem[1], {"parameter_id": problem[2]})
            return {"status": "already_registered", "profile_revision_id": ident}
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vehicle,))
        inserted = db.execute("""INSERT INTO v1_profile_revisions
            (profile_revision_id,device_id,vehicle_id,payload,content_hash)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            RETURNING profile_revision_id""",
            (ident,device["device_id"],vehicle,Jsonb(payload),signature)).fetchone()
        row = db.execute("""SELECT device_id,vehicle_id,content_hash
              FROM v1_profile_revisions WHERE profile_revision_id=%s""",(ident,)).fetchone()
        if (row["content_hash"] != signature or row["device_id"] != device["device_id"]
                or row["vehicle_id"] != vehicle):
            raise DomainError(409, "PROFILE_REVISION_CONFLICT", "Profile ID has different content")
    return {"status": "registered" if inserted else "already_registered", "profile_revision_id": ident}



def register_capability(device: dict, snapshot_id: str, payload: dict):
    """Idempotently store the complete capability snapshot and indexed parameter rows."""
    vehicle_id = device["vehicle_id"]
    if (payload["device_id"] != str(device["device_id"])
            or payload["vehicle_id"] != str(vehicle_id)):
        raise DomainError(403, "DEVICE_SCOPE", "Device or vehicle mismatch")
    fields = [p["parameter_id"] for p in payload["parameters"]]
    if len(fields) != len(set(fields)):
        raise DomainError(422, "DUPLICATE_PARAMETER", "Capability parameter repeated")
    signature = digest(payload)
    with connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE",
                   (vehicle_id,))
        inserted = db.execute("""
            INSERT INTO v1_capability_snapshots(snapshot_id,device_id,vehicle_id,
                logger_version,definition_fingerprint,observed_at,content_hash,payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING snapshot_id
        """, (snapshot_id,device["device_id"],vehicle_id,
              payload["logger_version"],payload["definition_fingerprint"],
              payload["observed_at"],signature,Jsonb(payload))).fetchone()
        row = db.execute("""
            SELECT device_id,vehicle_id,content_hash FROM v1_capability_snapshots
            WHERE snapshot_id=%s
        """, (snapshot_id,)).fetchone()
        if (row["device_id"] != device["device_id"]
                or row["vehicle_id"] != vehicle_id
                or row["content_hash"] != signature):
            raise DomainError(409, "CAPABILITY_SNAPSHOT_CONFLICT",
                              "Snapshot ID is already registered with different content")
        if inserted:
            for p in payload["parameters"]:
                db.execute("""
                    INSERT INTO v1_capability_parameters(snapshot_id,parameter_id,
                        name,unit,availability,evidence)
                    VALUES (%s,%s,%s,%s,%s,%s)
                """, (snapshot_id,p["parameter_id"],p["name"],p["unit"],
                      p["availability"],p.get("evidence")))
    return {"status":"registered" if inserted else "already_registered"}


def current_capability_snapshot(db, vehicle_id, device_id=None):
    """Snapshot ID that describes what can be measured now, or None (S11, IF-004).

    A list belongs to the device that reported it. Without ``device_id`` the vehicle's only
    device permitted to receive plans is meant; with none or several permitted, the newest list
    of any active device is returned. Revoked devices never count. ``observed_at`` is the device
    clock: a time ahead of our receipt is treated as the receipt time, so that one report made
    with a wrong clock cannot hide all later ones."""
    row = db.execute("""
        SELECT s.snapshot_id FROM v1_capability_snapshots s
        JOIN v1_devices d ON d.device_id=s.device_id AND d.revoked_at IS NULL
        WHERE s.vehicle_id=%(v)s AND s.device_id=COALESCE(%(d)s::uuid, (
            SELECT min(p.device_id::text)::uuid FROM v1_devices p
            WHERE p.vehicle_id=%(v)s AND p.revoked_at IS NULL AND p.plan_delivery_mode='simulated'
            HAVING count(*)=1), s.device_id)
        ORDER BY LEAST(s.observed_at,s.created_at) DESC, s.created_at DESC, s.snapshot_id LIMIT 1
    """, {"v": vehicle_id, "d": device_id}).fetchone()
    return row["snapshot_id"] if row else None


def _ensure_run(db, device, run_id):
    db.execute("""INSERT INTO v1_runs(run_id,device_id,vehicle_id) VALUES (%s,%s,%s)
        ON CONFLICT DO NOTHING""", (run_id,device["device_id"],device["vehicle_id"]))
    row = db.execute("SELECT device_id,vehicle_id FROM v1_runs WHERE run_id=%s", (run_id,)).fetchone()
    if row["device_id"] != device["device_id"] or row["vehicle_id"] != device["vehicle_id"]:
        raise DomainError(409, "RUN_CONFLICT", "Run belongs to another device or vehicle")


def _ensure_segment(db, run_id, segment_id, profile_id):
    if segment_id is None:
        return
    db.execute("""INSERT INTO v1_segments(segment_id,run_id,profile_revision_id)
        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (segment_id,run_id,profile_id))
    row = db.execute("SELECT run_id,profile_revision_id FROM v1_segments WHERE segment_id=%s FOR UPDATE",
                     (segment_id,)).fetchone()
    if row["run_id"] != UUID(run_id):
        raise DomainError(409, "SEGMENT_CONFLICT", "Segment belongs to a different run")
    if profile_id is not None:
        if row["profile_revision_id"] is None:
            db.execute("UPDATE v1_segments SET profile_revision_id=%s WHERE segment_id=%s",
                       (profile_id,segment_id))
        elif row["profile_revision_id"] != UUID(profile_id):
            raise DomainError(409, "SEGMENT_PROFILE_CONFLICT", "Segment profile changed without a new segment")


def _load_profiles(db, profile_ids):
    if not profile_ids:
        return {}
    return {str(r["profile_revision_id"]): {
                "device_id": r["device_id"], "vehicle_id": r["vehicle_id"],
                "sensor_kind": r["payload"].get("sensor_kind", "ecu"),
                "supported": {p["parameter_id"] for p in r["payload"]["parameters"]}}
            for r in db.execute("""SELECT profile_revision_id,device_id,vehicle_id,payload
                FROM v1_profile_revisions WHERE profile_revision_id=ANY(%s::uuid[])""",
                (list(profile_ids),))}


def _insert_records(db, vehicle_id, records, values):
    """Store validated records in batch order; ingest_seq stays consecutive per vehicle."""
    last = db.execute("""UPDATE v1_ingest_clock SET last_seq=last_seq+%s
           WHERE vehicle_id=%s RETURNING last_seq""", (len(records), vehicle_id)).fetchone()["last_seq"]
    first = last - len(records) + 1
    with db.cursor() as cur:
        cur.executemany("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,
             segment_id,kind,sequence,captured_at,source_kind,profile_revision_id,
             content_hash,payload,sensor_kind,ingest_seq)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(*row, first + i) for i, row in enumerate(records)])
    observations = [row[0] for row in records if row[5] == "observation"]
    if observations:
        _update_segments(db, observations)
    if values:
        record_ids, parameter_ids, numbers = zip(*values)
        db.execute("""INSERT INTO v1_values(record_id,parameter_id,value)
              SELECT * FROM unnest(%s::uuid[],%s::text[],%s::float8[])""",
            (list(record_ids), list(parameter_ids), [float(n) for n in numbers]))
        _update_latest(db, values)
        _update_buckets(db, record_ids, parameter_ids, numbers)


def _update_segments(db, record_ids):
    """Add the new observations to the summary of their segment (v1_segment_summary).

    Only records stored by this batch are passed in, so a resent record is never counted twice."""
    db.execute("""INSERT INTO v1_segment_summary AS s (segment_id,source_kind,sensor_kind,vehicle_id,run_id,
            n,first_at,last_at,first_received,last_received)
          SELECT segment_id, source_kind, COALESCE(sensor_kind,'ecu'), vehicle_id, run_id,
            count(*), min(captured_at), max(captured_at), min(received_at), max(received_at)
          FROM v1_records WHERE record_id=ANY(%s::uuid[])
          GROUP BY 1,2,3,4,5
          ON CONFLICT (segment_id,source_kind,sensor_kind) DO UPDATE SET n=s.n+EXCLUDED.n,
            first_at=least(s.first_at,EXCLUDED.first_at), last_at=greatest(s.last_at,EXCLUDED.last_at),
            first_received=least(s.first_received,EXCLUDED.first_received),
            last_received=greatest(s.last_received,EXCLUDED.last_received)""", (record_ids,))


def _update_latest(db, values):
    """Point v1_latest_values at the newest capture; a late, older one changes nothing.

    The caller holds the vehicle lock, so batches of one vehicle never interleave here."""
    # Order the records (at most 128), not the values (thousands): this runs on every batch.
    order = {str(r["record_id"]): (i, r["synthetic"]) for i, r in enumerate(db.execute(
        """SELECT record_id, source_kind='synthetic' AS synthetic FROM v1_records
           WHERE record_id=ANY(%s::uuid[]) ORDER BY captured_at, ingest_seq""",
        (list({v[0] for v in values}),)))}
    newest = {}
    for record_id, parameter_id, _ in values:
        position, synthetic = order[record_id]
        key = (parameter_id, synthetic)
        if key not in newest or newest[key][0] < position:
            newest[key] = (position, record_id)
    db.execute("""INSERT INTO v1_latest_values AS l
            (vehicle_id,parameter_id,synthetic,record_id,captured_at,ingest_seq)
          SELECT r.vehicle_id, n.parameter_id, r.source_kind='synthetic', r.record_id,
            r.captured_at, r.ingest_seq
          FROM unnest(%s::text[],%s::uuid[]) AS n(parameter_id,record_id)
          JOIN v1_records r ON r.record_id=n.record_id
          ON CONFLICT (vehicle_id,parameter_id,synthetic) DO UPDATE SET
            record_id=EXCLUDED.record_id, captured_at=EXCLUDED.captured_at, ingest_seq=EXCLUDED.ingest_seq
          WHERE (l.captured_at,l.ingest_seq) < (EXCLUDED.captured_at,EXCLUDED.ingest_seq)""",
        ([k[0] for k in newest], [record_id for _, record_id in newest.values()]))


def _update_buckets(db, record_ids, parameter_ids, numbers):
    """Add the new values to their ten-second summaries (v1_value_buckets).

    Only values stored by this batch are passed in, so a resent record is never counted twice."""
    db.execute("""INSERT INTO v1_value_buckets AS b (segment_id,parameter_id,synthetic,bucket_start,
            vehicle_id,run_id,profile_revision_id,n,total,lo,hi,first_at,last_at)
          SELECT r.segment_id, x.parameter_id, r.source_kind='synthetic',
            date_bin('10 seconds', r.captured_at, 'epoch'), r.vehicle_id, r.run_id, r.profile_revision_id,
            count(*), sum(x.value), min(x.value), max(x.value), min(r.captured_at), max(r.captured_at)
          FROM unnest(%s::uuid[],%s::text[],%s::float8[]) AS x(record_id,parameter_id,value)
          JOIN v1_records r ON r.record_id=x.record_id
          GROUP BY 1,2,3,4,5,6,7
          ON CONFLICT (segment_id,parameter_id,synthetic,bucket_start) DO UPDATE SET
            n=b.n+EXCLUDED.n, total=b.total+EXCLUDED.total,
            lo=least(b.lo,EXCLUDED.lo), hi=greatest(b.hi,EXCLUDED.hi),
            first_at=least(b.first_at,EXCLUDED.first_at), last_at=greatest(b.last_at,EXCLUDED.last_at)""",
        (list(record_ids), list(parameter_ids), [float(v) for v in numbers]))


def ingest_batch(device: dict, payload: dict):
    if payload["device_id"] != str(device["device_id"]) or payload["vehicle_id"] != str(device["vehicle_id"]):
        raise DomainError(403, "DEVICE_SCOPE", "Device or vehicle mismatch")
    recs = payload["records"]
    ids = [rec["record_id"] for rec in recs]
    if len(ids) != len(set(ids)):
        raise DomainError(422, "DUPLICATE_RECORD_IN_BATCH", "Repeated record ID in a single batch")
    duplicate_count = 0
    with connect() as db:
        vehicle_id = device["vehicle_id"]
        # Serializes both ingest commits and cursor watermark creation, per vehicle.
        v = db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE",
                       (vehicle_id,)).fetchone()
        if not v:
            raise DomainError(403, "DEVICE_SCOPE", "Vehicle not registered")
        _ensure_run(db, device, payload["run_id"])
        db.execute("""INSERT INTO v1_ingest_clock(vehicle_id,last_seq) VALUES (%s,0)
            ON CONFLICT DO NOTHING""", (vehicle_id,))
        # One lookup per batch, not per record: a full batch is 128 records and every
        # round trip is multiplied by it. The vehicle lock above keeps these answers valid
        # until commit; what this batch itself adds is tracked in seen_sequences/segments.
        known = {str(r["record_id"]): r["content_hash"] for r in db.execute(
            "SELECT record_id,content_hash FROM v1_records WHERE record_id=ANY(%s::uuid[])",
            (ids,))}
        observations = [rec for rec in recs if rec["kind"] == "observation"]
        profiles = _load_profiles(db, {rec["profile_revision_id"] for rec in observations})
        seen_sequences = {r["sequence"] for r in db.execute(
            """SELECT sequence FROM v1_records
               WHERE run_id=%s AND kind='observation' AND sequence=ANY(%s)""",
            (payload["run_id"], [rec["sequence"] for rec in observations]))} if observations else set()
        segments = set()
        new_records, new_values = [], []
        for rec in recs:
            rec_hash = digest({"device_id": payload["device_id"], "vehicle_id": payload["vehicle_id"],
                               "run_id": payload["run_id"], "record": rec})
            if rec["record_id"] in known:
                if known[rec["record_id"]] != rec_hash:
                    raise DomainError(409, "RECORD_ID_CONFLICT",
                                      "Record ID is already used for different data",
                                      {"record_id": rec["record_id"]})
                duplicate_count += 1
                continue
            if rec["kind"] == "observation":
                p = profiles.get(rec["profile_revision_id"])
                if not p:
                    raise DomainError(422, "UNKNOWN_PROFILE_REVISION", "Register profile definition first",
                                      {"record_id": rec["record_id"]})
                if p["device_id"] != device["device_id"] or p["vehicle_id"] != vehicle_id:
                    raise DomainError(409, "PROFILE_SCOPE", "Profile belongs to another device or vehicle")
                sensor_kind = p["sensor_kind"]
                fields = [v["parameter_id"] for v in rec["values"]]
                if len(fields) != len(set(fields)) or not p["supported"].issuperset(fields):
                    raise DomainError(422, "PARAMETER_MISMATCH", "Invalid or duplicate parameter",
                                      {"record_id": rec["record_id"]})
                if rec["source_kind"] not in sensors.ALLOWED_SOURCES[sensor_kind]:
                    # GNSS/IMU must never be stored as ECU, nor ECU as a device sensor.
                    raise DomainError(422, "SOURCE_KIND_MISMATCH",
                                      "source_kind is not valid for the profile sensor kind",
                                      {"record_id": rec["record_id"],
                                       "sensor_kind": sensor_kind})
                bad_value = sensors.value_problem(sensor_kind, rec["values"])
                if bad_value:
                    raise DomainError(422, bad_value[0], "Sensor value failed validation",
                                      {"record_id": rec["record_id"],
                                       "parameter_id": bad_value[1]})
                if rec["sequence"] in seen_sequences:
                    raise DomainError(409, "SEQUENCE_CONFLICT", "Sequence already used by another record",
                                      {"record_id": rec["record_id"]})
                seen_sequences.add(rec["sequence"])
                segment = (rec["segment_id"], rec["profile_revision_id"])
                new_values += [(rec["record_id"], v["parameter_id"], v["value"]) for v in rec["values"]]
            else:
                sensor_kind = None
                if rec["source_kind"] not in ("ecu", "synthetic", "agent"):
                    raise DomainError(422, "SOURCE_KIND_MISMATCH",
                                      "device_sensor is valid only for GNSS/IMU observations",
                                      {"record_id": rec["record_id"]})
                segment = (rec.get("segment_id"), None)
            if segment not in segments:
                _ensure_segment(db, payload["run_id"], *segment)
                segments.add(segment)
            new_records.append((rec["record_id"],device["device_id"],vehicle_id,payload["run_id"],
                 rec.get("segment_id"),rec["kind"],rec.get("sequence"),
                 rec["captured_at"],rec["source_kind"],rec.get("profile_revision_id"),
                 rec_hash,Jsonb(rec),sensor_kind))
        if new_records:
            _insert_records(db, vehicle_id, new_records, new_values)
        new_count = len(new_records)
        # db context commits only if all checks, inserts and indexes succeeded.
    return {"status":"committed","batch_id":payload["batch_id"],
            "record_count":len(recs),"inserted_count":new_count,"duplicate_count":duplicate_count}


def update_status(device, payload):
    if payload["device_id"] != str(device["device_id"]) or payload["vehicle_id"] != str(device["vehicle_id"]):
        raise DomainError(403,"DEVICE_SCOPE","Device or vehicle mismatch")
    with connect() as db:
        db.execute("""INSERT INTO v1_device_status(device_id,vehicle_id,reported_at,state)
            VALUES(%s,%s,%s,%s) ON CONFLICT (device_id) DO UPDATE SET
            reported_at=EXCLUDED.reported_at,received_at=now(),state=EXCLUDED.state
            WHERE v1_device_status.reported_at<=EXCLUDED.reported_at""",
            (device["device_id"],device["vehicle_id"],payload["reported_at"],Jsonb(payload)))
        ts = db.execute("SELECT now() AS received").fetchone()["received"]
    return {"status":"recorded","server_received_at":ts.isoformat()}


def recent_records(device, limit: int = 100):
    with connect() as db:
        rows=db.execute("""SELECT record_id,run_id,segment_id,sequence,captured_at,
                 source_kind,COALESCE(sensor_kind,'ecu') AS sensor_kind,
                 profile_revision_id,payload,ingest_seq FROM v1_records WHERE vehicle_id=%s AND kind='observation'
                 ORDER BY ingest_seq DESC LIMIT %s""",(device["vehicle_id"],limit)).fetchall()
    return {"rows":[{"record_id":str(r["record_id"]), "run_id":str(r["run_id"]),
                      "segment_id":str(r["segment_id"]),
                      "profile_revision_id":str(r["profile_revision_id"]),
                      "sensor_kind":r["sensor_kind"],
                      "sequence":r["sequence"],"captured_at":r["captured_at"].isoformat(),
                      "source_kind":r["source_kind"],"values":r["payload"]["values"],
                      "ingest_seq":r["ingest_seq"]} for r in rows],"returned":len(rows)}
