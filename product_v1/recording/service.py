"""Request a recording start and look up its result (contract §2.7, §4).

Same authorization, device permission and refusal style as the direct measurement change
(``measurement.direct``). A refused request changes nothing.
"""
from uuid import uuid4

from ..display.service import delivery_enabled
from ..measurement._activation import pending_safety_commands
from ..measurement.delivery import STATUS_FRESH_SECONDS
from ..measurement.direct import _choose_device, _refused
from ..measurement.errors import PlanError
from ..measurement.review import actor
from ..measurement.service import _connect, _require, _uuid, _vehicle_exists
from ..principal import Principal
from .state import OPEN, SELECT_SQL, close_overdue, overdue

DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS = 120, 30, 600


def request_recording_start(principal: Principal, vehicle_id, device_id=None,
                            expires_in_seconds: int = DEFAULT_SECONDS) -> dict:
    """Ask ONE permitted device to start recording. ``accepted`` means queued, never started."""
    vid = _require(principal, "planner", vehicle_id)
    wanted = _uuid(device_id, "device_id") if device_id is not None else None
    if type(expires_in_seconds) is not int or not (
            MIN_SECONDS <= expires_in_seconds <= MAX_SECONDS):
        raise PlanError("invalid_argument", "expires_in_seconds out of range",
                        {"field": "expires_in_seconds", "min": MIN_SECONDS, "max": MAX_SECONDS})
    with _connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        _vehicle_exists(db, vid)
        device, refusal = _choose_device(db, vid, wanted)
        if refusal:
            return refusal
        if not delivery_enabled(db):
            return _refused("delivery_disabled")
        if pending_safety_commands(db, vid):
            return _refused("safety_command_pending")
        current = db.execute(SELECT_SQL + " WHERE r.device_id=%s AND r.status=ANY(%s)",
                             (device, list(OPEN))).fetchone()
        if current and not overdue(current):
            return _accepted("already_requested", current)
        if current:
            close_overdue(db, current)
        # clock_timestamp(): waiting for the lock must not make the request look older than it is.
        row = db.execute("""
            INSERT INTO v1_recording_requests(recording_request_id,vehicle_id,device_id,
              requested_by,issued_at,expires_at)
            SELECT %s,%s,%s,%s,t,t+make_interval(secs=>%s) FROM (SELECT clock_timestamp() AS t) x
            RETURNING *
        """, (uuid4(), vid, device, principal.subject[:256], expires_in_seconds)).fetchone()
    return _accepted("queued", row)


def _accepted(state, row):
    return {"accepted": True, "state": state, "started": False,
            "message": ("The same start was already requested and is still open. "
                        if state == "already_requested" else "")
            + "Recording has NOT started yet: the device fetches the request and starts when the "
              "ECU answers. Check get_recording_status.",
            "recording_request_id": str(row["recording_request_id"]),
            "device_id": str(row["device_id"]), "expires_at": row["expires_at"].isoformat()}


def _view(db, row) -> dict:
    status, reason = (("expired", "expired") if overdue(row)
                      else (row["status"], row["status_reason"]))
    outcome = {"queued": "fetched_by_device" if row["fetched_at"] else "waiting_for_device",
               "waiting_ecu": "waiting_for_ecu"}.get(status, status)
    received = status == "started" and db.execute("""
        SELECT 1 FROM v1_records WHERE run_id=%s AND device_id=%s AND vehicle_id=%s
          AND kind='observation' AND COALESCE(sensor_kind,'ecu')='ecu' LIMIT 1
    """, (row["run_id"], row["device_id"], row["vehicle_id"])).fetchone() is not None
    return {"recording_request_id": str(row["recording_request_id"]),
            "vehicle_id": str(row["vehicle_id"]), "device_id": str(row["device_id"]),
            "outcome": outcome, "reason": reason,
            "run_id": str(row["run_id"]) if row["run_id"] else None,
            "data_received": received, "requested_by": actor(row["requested_by"]),
            "issued_at": row["issued_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
            "fetched_at": row["fetched_at"].isoformat() if row["fetched_at"] else None,
            "updated_at": row["updated_at"].isoformat()}


def recording_state(logger_state, reason, fresh) -> str:
    if not fresh:
        return "unknown"
    if logger_state in ("logging", "stopped", "not_started") and reason == "waiting_for_ecu":
        return "waiting_for_ecu"
    if logger_state in ("stopped", "not_started"):
        return "stopped_by_user" if reason == "stopped_by_user" else "stopped"
    return {"logging": "recording"}.get(logger_state, logger_state)


def _device_state(db, device_id) -> dict:
    r = db.execute("""
        SELECT state, reported_at, received_at,
               received_at>now()-make_interval(secs=>%s) AS fresh
        FROM v1_device_status WHERE device_id=%s
    """, (STATUS_FRESH_SECONDS, device_id)).fetchone()
    if r is None:
        return {"device_id": str(device_id), "recording_state": "unknown", "logger_state": None,
                "logger_state_reason": None, "reported_at": None, "received_at": None}
    logger, reason = r["state"].get("logger_state"), r["state"].get("logger_state_reason")
    return {"device_id": str(device_id), "recording_state": recording_state(logger, reason, r["fresh"]),
            "logger_state": logger, "logger_state_reason": reason,
            "reported_at": r["reported_at"].isoformat(), "received_at": r["received_at"].isoformat()}


def get_recording_status(principal: Principal, vehicle_id, recording_request_id=None) -> dict:
    """One request (default: the vehicle's newest) and what the device last reported about itself."""
    vid = _require(principal, "reader", vehicle_id)
    rid = (_uuid(recording_request_id, "recording_request_id")
           if recording_request_id is not None else None)
    with _connect() as db:
        _vehicle_exists(db, vid)
        row = db.execute(SELECT_SQL + """ WHERE r.vehicle_id=%s
            AND (%s::uuid IS NULL OR r.recording_request_id=%s)
            ORDER BY r.issued_at DESC, r.recording_request_id LIMIT 1""", (vid, rid, rid)).fetchone()
        if row is None and rid is not None:
            raise PlanError("not_found", "Recording request not found")
        # Without a named request the current device counts, not one that was replaced since.
        device = None if rid else _choose_device(db, vid, None)[0]
        if device is None and row is not None:
            device = row["device_id"]
        return {"request": _view(db, row) if row else None,
                "device": _device_state(db, device) if device else None}
