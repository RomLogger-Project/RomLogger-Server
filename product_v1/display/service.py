"""Request, cancel and look up display changes (contract §4, §5, §8).

Same authorization, device permission and refusal style as the direct measurement change
(``measurement.direct``). A refused request changes nothing.
"""
import os
from uuid import uuid4

from psycopg.types.json import Jsonb

from .. import store
from ..measurement import delivery as plan_delivery
from ..measurement._activation import pending_safety_commands
from ..measurement.direct import MESSAGES as DIRECT_MESSAGES, _choose_device
from ..measurement.errors import PlanError
from ..measurement.review import actor
from ..measurement.service import _catalog, _connect, _require, _uuid, _vehicle_exists
from ..principal import Principal
from . import presets
from .state import OPEN, SELECT_SQL, close, closing, plan_problem, waiting_for_plan

DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS = 3600, 60, 86400
LIST_MAX = 50
MESSAGES = {
    **DIRECT_MESSAGES,
    "validation_failed": "The requested display is not possible as asked. Nothing was changed.",
    "linked_plan_not_available": "That measurement plan was not sent to this device, did not "
                                 "succeed, or is no longer the current one.",
}


def delivery_enabled() -> bool:
    return all(os.environ.get(f) == "true"
               for f in ("ROMLOGGER_ENABLE_COMMAND_CLAIM", plan_delivery.ENV_FLAG))


def _refused(reason, **facts):
    return {"accepted": False, "state": "refused", "reason": reason,
            "message": MESSAGES[reason], **facts}


def list_display_options(principal: Principal, vehicle_id) -> dict:
    """Built-in presets and the items a custom display may contain."""
    vid = _require(principal, "reader", vehicle_id)
    with _connect() as db:
        _vehicle_exists(db, vid)
        _, entries = _catalog(db, vid)
    known = presets.items(entries)
    return {
        "presets": [{"preset_id": p["presetId"], "name": p["name"],
                     "parameter_ids": [w["parameterId"] for w in p["widgets"]]}
                    for p in presets.BUILT_IN.values()],
        "items": [{**known[pid], "display_units": list(presets.display_units(known[pid]["unit"])),
                   "range_required": presets.defaults(known[pid]) is None}
                  for pid in sorted(known)],
        "styles": list(presets.STYLES), "limits": presets.LIMITS}


def _definition(preset) -> dict:
    return {k: v for k, v in preset.items() if k != "version"}


def request_display_change(principal: Principal, vehicle_id, preset_id=None, widgets=None,
                           name=None, after_plan_revision_id=None, device_id=None,
                           expires_in_seconds: int | None = None) -> dict:
    """Queue ONE display for ONE permitted device. Name a built-in ``preset_id`` or
    ``widgets``, not both. ``accepted`` means queued, never shown. By default it is valid for an
    hour, or as long as the linked plan may still wait for a recording."""
    vid = _require(principal, "planner", vehicle_id)
    if (preset_id is None) == (widgets is None):
        raise PlanError("invalid_argument", "Give either preset_id or widgets",
                        {"field": "preset_id"})
    if preset_id is not None and name is not None:
        raise PlanError("invalid_argument", "name belongs to widgets", {"field": "name"})
    wanted = _uuid(device_id, "device_id") if device_id is not None else None
    after = (_uuid(after_plan_revision_id, "after_plan_revision_id")
             if after_plan_revision_id is not None else None)
    if expires_in_seconds is not None and (type(expires_in_seconds) is not int or not (
            MIN_SECONDS <= expires_in_seconds <= MAX_SECONDS)):
        raise PlanError("invalid_argument", "expires_in_seconds out of range",
                        {"field": "expires_in_seconds", "min": MIN_SECONDS, "max": MAX_SECONDS})
    with _connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        _vehicle_exists(db, vid)
        device, refusal = _choose_device(db, vid, wanted)
        if refusal:
            return refusal
        if preset_id is not None:
            preset = presets.BUILT_IN.get(preset_id) if isinstance(preset_id, str) else None
            if preset is None:
                return _refused("validation_failed", problems=[
                    {"code": "UNKNOWN_PRESET", "supported": list(presets.BUILT_IN)}])
            source = "built_in"
        else:
            _, entries = _catalog(db, vid, device)
            preset, problems = presets.build_custom(
                "AI display" if name is None else name, widgets, presets.items(entries))
            if problems:
                return _refused("validation_failed", problems=problems)
            source = "custom"
        if not delivery_enabled():
            return _refused("delivery_disabled")
        if pending_safety_commands(db, vid):
            return _refused("safety_command_pending")
        if after is not None:
            row = db.execute("""
                SELECT t.state, (SELECT CASE WHEN c.status='queued' AND c.expires_at<=now()
                                             THEN 'expired' ELSE c.status END
                                 FROM v1_command_requests c
                                 WHERE c.plan_revision_id=p.plan_revision_id AND c.device_id=%s
                                   AND c.action='apply_measurement_plan'
                                 ORDER BY c.issued_at DESC, c.command_id LIMIT 1) AS status,
                       COALESCE((SELECT ceil(extract(epoch FROM max(c.expires_at)-now()))::int
                                 FROM v1_command_requests c
                                 WHERE c.plan_revision_id=p.plan_revision_id AND c.device_id=%s
                                   AND c.action='apply_measurement_plan'), 0) AS remaining
                FROM v1_plan_revisions p JOIN v1_tasks t ON t.task_id=p.task_id
                WHERE p.plan_revision_id=%s AND t.vehicle_id=%s
            """, (device, device, after, vid)).fetchone()
            if row is None or plan_problem(row["status"], row["state"]):
                return _refused("linked_plan_not_available")
            if expires_in_seconds is None:
                expires_in_seconds = min(MAX_SECONDS, max(DEFAULT_SECONDS, row["remaining"]))
        if expires_in_seconds is None:
            expires_in_seconds = DEFAULT_SECONDS
        current = db.execute(SELECT_SQL + " WHERE r.device_id=%s AND r.status=ANY(%s)",
                             (device, list(OPEN))).fetchone()
        if current:
            closed = closing(current)
            if closed:
                close(db, current, *closed)
            elif (current["source"], current["after_plan_revision_id"],
                  _definition(current["preset"])) == (source, after, _definition(preset)):
                return _accepted("already_requested", current)
            else:
                close(db, current, "superseded", "replaced_by_newer_request")
        if source == "custom":
            last = db.execute("""SELECT preset FROM v1_display_requests
                WHERE vehicle_id=%s AND source='custom'
                ORDER BY preset_version DESC LIMIT 1""", (vid,)).fetchone()
            version = (1 if last is None else last["preset"]["version"]
                       + (_definition(last["preset"]) != _definition(preset)))
            preset = {**preset, "version": version}
        row = db.execute("""
            INSERT INTO v1_display_requests(display_request_id,vehicle_id,device_id,source,
              preset_id,preset_version,preset,content_hash,after_plan_revision_id,requested_by,
              issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now()+make_interval(secs=>%s))
            RETURNING *
        """, (uuid4(), vid, device, source, preset["presetId"], preset["version"], Jsonb(preset),
              store.digest(preset), after, principal.subject[:256],
              expires_in_seconds)).fetchone()
    return _accepted("queued", row,
                     superseded_request_id=(str(current["display_request_id"])
                                            if current and not closed else None))


def _accepted(state, row, **facts):
    linked = row["after_plan_revision_id"]
    return {"accepted": True, "state": state, "applied": False,
            "message": ("The same display was already requested and is still open. "
                        if state == "already_requested" else "")
            + "It is NOT shown yet: the device fetches it"
            + (" after the measurement change has succeeded" if linked else "")
            + " and then switches, also while driving (an older app version waits until the "
              "vehicle is stopped). Check get_display_status.",
            "display_request_id": str(row["display_request_id"]),
            "device_id": str(row["device_id"]), "preset": row["preset"],
            "after_plan_revision_id": str(linked) if linked else None,
            "expires_at": row["expires_at"].isoformat(), **facts}


def _view(row) -> dict:
    closed = closing(row)
    status, reason = closed or (row["status"], row["status_reason"])
    outcome = status
    if status == "queued":
        outcome = ("waiting_for_measurement" if waiting_for_plan(row)
                   else "fetched_by_device" if row["fetched_at"] else "waiting_for_device")
    return {"display_request_id": str(row["display_request_id"]),
            "vehicle_id": str(row["vehicle_id"]), "device_id": str(row["device_id"]),
            "outcome": outcome, "reason": reason, "source": row["source"],
            "preset": row["preset"],
            "after_plan_revision_id": (str(row["after_plan_revision_id"])
                                       if row["after_plan_revision_id"] else None),
            "requested_by": actor(row["requested_by"]),
            "issued_at": row["issued_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
            "fetched_at": row["fetched_at"].isoformat() if row["fetched_at"] else None,
            "updated_at": row["updated_at"].isoformat(),
            "can_cancel": status in OPEN}


def _shown(db, device_id):
    """What this device last reported as shown (device clock), or None."""
    r = db.execute("""
        SELECT payload, reported_at FROM v1_display_reports
        WHERE device_id=%s AND payload->>'displayed_preset_id' IS NOT NULL
        ORDER BY reported_at DESC, received_at DESC LIMIT 1
    """, (device_id,)).fetchone()
    return r and {"preset_id": r["payload"]["displayed_preset_id"],
                  "version": r["payload"].get("displayed_preset_version"),
                  "reported_at": r["reported_at"].isoformat()}


def get_display_status(principal: Principal, vehicle_id, display_request_id=None) -> dict:
    """One request (default: the vehicle's newest) and what its device last reported showing."""
    vid = _require(principal, "reader", vehicle_id)
    rid = (_uuid(display_request_id, "display_request_id")
           if display_request_id is not None else None)
    with _connect() as db:
        _vehicle_exists(db, vid)
        row = db.execute(SELECT_SQL + """ WHERE r.vehicle_id=%s
            AND (%s::uuid IS NULL OR r.display_request_id=%s)
            ORDER BY r.issued_at DESC, r.display_request_id LIMIT 1""", (vid, rid, rid)).fetchone()
        if row is None:
            if rid is not None:
                raise PlanError("not_found", "Display request not found")
            return {"request": None, "last_reported_display": None}
        return {"request": _view(row), "last_reported_display": _shown(db, row["device_id"])}


def list_display_requests(principal: Principal, vehicle_id, limit: int = 20) -> dict:
    vid = _require(principal, "reader", vehicle_id)
    if type(limit) is not int or not 1 <= limit <= LIST_MAX:
        raise PlanError("invalid_argument", "limit out of range",
                        {"field": "limit", "min": 1, "max": LIST_MAX})
    with _connect() as db:
        _vehicle_exists(db, vid)
        rows = db.execute(SELECT_SQL + """ WHERE r.vehicle_id=%s
            ORDER BY r.issued_at DESC, r.display_request_id LIMIT %s""", (vid, limit)).fetchall()
    return {"requests": [_view(r) for r in rows]}


def cancel_display_request(principal: Principal, vehicle_id, display_request_id) -> dict:
    """Withdraw an open request. A device that already switched still reports that."""
    vid = _require(principal, "planner", vehicle_id)
    rid = _uuid(display_request_id, "display_request_id")
    with _connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        row = db.execute(SELECT_SQL + " WHERE r.vehicle_id=%s AND r.display_request_id=%s",
                         (vid, rid)).fetchone()
        if row is None:
            raise PlanError("not_found", "Display request not found")
        if row["status"] not in OPEN or closing(row):
            raise PlanError("conflict", "The display request is already closed")
        close(db, row, "cancelled", "cancelled_by_requester")
    return {"display_request_id": str(rid), "state": "cancelled"}
