"""Device side of display delivery: offer the open request, record reports (contract §2).

An offer is not a lease: applying a display twice is harmless, so the same request is
offered until it is closed and there is no ``unknown`` state to resolve.
"""
from uuid import UUID

from psycopg.types.json import Jsonb

from .. import store
from ..commands import _check_scope
from ..measurement import delivery as plan_delivery
from ..measurement._activation import pending_safety_commands
from .service import delivery_enabled
from .state import DEVICE_FINAL, OPEN, SELECT_SQL, close, closing, waiting_for_plan

NONE = {"status": "none", "display": None}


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
        closed = closing(row)
        if closed:
            close(db, row, *closed)
            return NONE
        if waiting_for_plan(row) or pending_safety_commands(db, device["vehicle_id"]):
            return NONE
        if row["fetched_at"] is None:
            db.execute("""UPDATE v1_display_requests SET fetched_at=now(),updated_at=now()
                          WHERE display_request_id=%s""", (row["display_request_id"],))
    after = row["after_plan_revision_id"]
    return {"status": "offered", "display": {
        "display_request_id": str(row["display_request_id"]),
        "device_id": str(row["device_id"]), "vehicle_id": str(row["vehicle_id"]),
        "source": row["source"], "after_plan_revision_id": str(after) if after else None,
        "issued_at": row["issued_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
        "content_hash": row["content_hash"], "preset": row["preset"]}}


def report(device, display_request_id, body):
    """Accepted whatever the current delivery switches say: a stop never discards results."""
    _check_scope(device, body)
    if str(display_request_id) != body["display_request_id"]:
        raise store.DomainError(422, "DISPLAY_ID_MISMATCH", "Path and body IDs differ")
    signature, state = store.digest(body), body["state"]
    with store.connect() as db:
        _lock(db, device)
        old = db.execute("""SELECT display_request_id,device_id,content_hash
            FROM v1_display_reports WHERE report_id=%s""", (body["report_id"],)).fetchone()
        if old:
            if (old["display_request_id"] != UUID(body["display_request_id"])
                    or old["device_id"] != device["device_id"]
                    or old["content_hash"] != signature):
                raise store.DomainError(409, "REPORT_ID_CONFLICT",
                                        "Report ID already used with different content")
            return {"status": "already_recorded"}
        row = db.execute(SELECT_SQL + """ WHERE r.display_request_id=%s AND r.device_id=%s
                AND r.vehicle_id=%s AND r.fetched_at IS NOT NULL""",
                         (display_request_id, device["device_id"],
                          device["vehicle_id"])).fetchone()
        if row is None:
            raise store.DomainError(404, "DISPLAY_NOT_FOUND",
                                    "No display request was delivered to this device by that ID")
        if state == "applied" and (
                body["displayed_preset_id"] != row["preset_id"]
                or (row["source"] == "custom"
                    and body["displayed_preset_version"] != row["preset_version"])):
            raise store.DomainError(422, "DISPLAYED_PRESET_MISMATCH",
                                    "The displayed preset is not the requested one")
        final = db.execute("""SELECT state FROM v1_display_reports
            WHERE display_request_id=%s AND state=ANY(%s) LIMIT 1""",
                           (display_request_id, list(DEVICE_FINAL))).fetchone()
        if final and final["state"] != state:
            raise store.DomainError(409, "DISPLAY_STATE_CONFLICT",
                                    "The device already reported a final result")
        if state == "held" and (row["status"] not in OPEN or closing(row)):
            raise store.DomainError(409, "DISPLAY_NOT_OPEN",
                                    "The request is no longer valid; keep the current display")
        db.execute("""INSERT INTO v1_display_reports
              (report_id,display_request_id,device_id,state,reported_at,content_hash,payload)
              VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (body["report_id"], display_request_id, device["device_id"], state,
                    body["reported_at"], signature, Jsonb(body)))
        if not final:
            # The device's result also corrects a request the Server had closed meanwhile.
            close(db, row, state, body.get("result_reason"))
    return {"status": "recorded"}
