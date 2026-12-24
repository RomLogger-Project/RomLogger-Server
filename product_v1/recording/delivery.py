"""Device side of a recording start: offer the open request, record reports (contract §2).

An offer is not a lease: the same request is offered until it is closed, and the device
starts at most once per ID. There is no ``unknown`` state to resolve.
"""
from uuid import UUID

from psycopg.types.json import Jsonb

from .. import store
from ..commands import _check_scope
from ..display.service import delivery_enabled
from ..measurement import delivery as plan_delivery
from ..measurement._activation import pending_safety_commands
from .state import DEVICE_FINAL, OPEN, SELECT_SQL, close, close_overdue, overdue

NONE = {"status": "none", "recording": None}


def _lock(db, device):
    db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE",
               (device["vehicle_id"],))


def claim(device, body):
    _check_scope(device, body)
    if not delivery_enabled():
        return NONE
    with store.connect() as db:
        _lock(db, device)
        if not plan_delivery.plan_delivery_enabled(db, device["device_id"]):
            return NONE
        row = db.execute(SELECT_SQL + """ WHERE r.device_id=%s AND r.vehicle_id=%s
                AND r.status=ANY(%s)""",
                         (device["device_id"], device["vehicle_id"], list(OPEN))).fetchone()
        if row is None:
            return NONE
        if overdue(row):
            close_overdue(db, row)
            return NONE
        if pending_safety_commands(db, device["vehicle_id"]):
            return NONE
        if row["fetched_at"] is None:
            db.execute("""UPDATE v1_recording_requests SET fetched_at=now(),updated_at=now()
                          WHERE recording_request_id=%s""", (row["recording_request_id"],))
    return {"status": "offered", "recording": {
        "recording_request_id": str(row["recording_request_id"]),
        "device_id": str(row["device_id"]), "vehicle_id": str(row["vehicle_id"]),
        "action": "start",
        "issued_at": row["issued_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
        # Counted by the device with its monotonic clock from the moment it sent the request.
        "age_seconds": row["age_seconds"], "valid_for_seconds": row["valid_for_seconds"]}}


def report(device, recording_request_id, body):
    """Accepted whatever the current delivery switches say: a stop never discards results."""
    _check_scope(device, body)
    if str(recording_request_id) != body["recording_request_id"]:
        raise store.DomainError(422, "RECORDING_ID_MISMATCH", "Path and body IDs differ")
    signature, state = store.digest(body), body["state"]
    with store.connect() as db:
        _lock(db, device)
        old = db.execute("""SELECT recording_request_id,device_id,content_hash
            FROM v1_recording_reports WHERE report_id=%s""", (body["report_id"],)).fetchone()
        if old:
            if (old["recording_request_id"] != UUID(body["recording_request_id"])
                    or old["device_id"] != device["device_id"]
                    or old["content_hash"] != signature):
                raise store.DomainError(409, "REPORT_ID_CONFLICT",
                                        "Report ID already used with different content")
            return {"status": "already_recorded"}
        row = db.execute(SELECT_SQL + """ WHERE r.recording_request_id=%s AND r.device_id=%s
                AND r.vehicle_id=%s AND r.fetched_at IS NOT NULL""",
                         (recording_request_id, device["device_id"],
                          device["vehicle_id"])).fetchone()
        if row is None:
            raise store.DomainError(404, "RECORDING_NOT_FOUND",
                                    "No recording request was delivered to this device by that ID")
        final = db.execute("""SELECT state FROM v1_recording_reports
            WHERE recording_request_id=%s AND state=ANY(%s) LIMIT 1""",
                           (recording_request_id, list(DEVICE_FINAL))).fetchone()
        if final and final["state"] != state:
            raise store.DomainError(409, "RECORDING_STATE_CONFLICT",
                                    "The device already reported a final result")
        if state == "waiting_ecu" and (row["status"] not in OPEN or row["is_expired"]):
            raise store.DomainError(409, "RECORDING_NOT_OPEN",
                                    "The request is no longer valid; stop trying to start")
        db.execute("""INSERT INTO v1_recording_reports
              (report_id,recording_request_id,device_id,state,reported_at,content_hash,payload)
              VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (body["report_id"], recording_request_id, device["device_id"], state,
                    body["reported_at"], signature, Jsonb(body)))
        if not final:
            # Also corrects a request the Server had closed as expired meanwhile.
            close(db, row, state, body.get("result_reason"), body.get("run_id"))
    return {"status": "recorded"}
