"""Direct measurement change (M3.1 #154): one authorized request -> technical checks -> queued.

The owner's decision: a change of READ items and rates needs no per-plan approval, hash
restatement or renewable grant. What stands in for them:

* the caller is authenticated and holds the ``planner`` role for this vehicle,
* the owner permitted plan delivery for the device once (``plan_delivery_mode``) and the
  standing delivery switch is on,
* the technical validation below passes, and
* the device's own permission, safety gate, capacity check and user stop still decide.

The existing approval scope / decision rows are written because delivery (claim, receipt
re-check) is built on them. They name the requester with the ``direct:`` prefix and a fixed
reason, so the history never claims that a human reviewed the plan. The scope covers
only this request and ends with it; nothing is renewed.

Everything happens in one transaction under the vehicle row lock. A refused request
changes nothing: the current plan, its commands and its task stay as they are.
"""
import os

from ..principal import Principal
from . import capacity, delivery
from ._activation import (ACTION, WAITING_SECONDS, activate, insert_apply_command,
                          pending_safety_commands)
from .errors import PlanError
from .service import (DIRECT_ACTOR, _catalog, _clean_purpose, _connect, _parse_parameters,
                      _require, _uuid, _vehicle_exists, store_revision, validate_parameters)

DEFAULT_SECONDS, MIN_SECONDS = 900, 60
DIRECT_REASON = ("Accepted automatically: direct change request, technical validation passed "
                 "(no human approval)")
MESSAGES = {
    "validation_failed": "The requested items or rates cannot be measured as asked. Nothing was changed.",
    "delivery_disabled": "Plan delivery is switched off on the Server.",
    "no_permitted_device": "No active device of this vehicle is permitted to receive plans. "
                           "The owner permits a device once, on the Server.",
    "device_not_permitted": "This device is not an active, permitted device of the vehicle.",
    "device_ambiguous": "Several devices are permitted. Name one of them as device_id.",
    "safety_command_pending": "An unresolved stop command exists for this vehicle.",
    "change_in_progress": "A device is taking or applying an earlier change. Check its status and "
                          "ask again when it has finished.",
    "device_state_unresolved": "The result of an earlier change is not known. The device must "
                               "report it, or the owner must resolve it on the Server.",
}


def _refused(reason, **facts):
    return {"accepted": False, "state": "refused", "reason": reason,
            "message": MESSAGES[reason], **facts}


def _suggestions(problems, snapshot_id):
    out = []
    if snapshot_id is None and any(p["code"] == "UNKNOWN_PARAMETER" for p in problems):
        out.append("The device has not reported which ECU items it can read. It sends the list "
                   "itself once connected; ask again after list_plannable_parameters shows ECU items.")
    for p in problems:
        code = p["code"]
        if code == "KLINE_CAPACITY":
            out.append(f"Use {p['max_rate_hz']} Hz or less for the ECU items, request fewer of them, "
                       "or omit rate_hz on all of them to read as fast as the device can.")
        elif code == "MIXED_RATES":
            out.append(f"Use one rate for all {p['sensor_kind']} items.")
        elif code == "RATE_TOO_LOW":
            out.append(f"Use {p['min_rate_hz']} Hz or more for the {p['sensor_kind']} items.")
        elif code == "RATE_TOO_HIGH":
            out.append(f"Use {p['max_rate_hz']} Hz or less for {p['parameter_id']}.")
        elif code == "TOO_MANY_PARAMETERS":
            out.append(f"Request at most {p['max_parameters']} items.")
        elif code in ("UNKNOWN_PARAMETER", "UNSUPPORTED_PARAMETER"):
            out.append("Choose items from list_plannable_parameters that are not 'unsupported'.")
    return list(dict.fromkeys(out))


def _choose_device(db, vid, wanted):
    """Return (device_id, None) or (None, refusal). Never guesses between devices."""
    permitted = [r["device_id"] for r in db.execute("""
        SELECT device_id FROM v1_devices WHERE vehicle_id=%s AND revoked_at IS NULL
          AND plan_delivery_mode='simulated' ORDER BY device_id
    """, (vid,)).fetchall()]
    if wanted is not None:
        return (wanted, None) if wanted in permitted else (None, _refused("device_not_permitted"))
    if not permitted:
        return None, _refused("no_permitted_device")
    if len(permitted) > 1:
        return None, _refused("device_ambiguous", device_ids=[str(d) for d in permitted])
    return permitted[0], None


def _same_open_request(commands, device, parameters):
    """The current plan already asks this device for exactly these items: a retry."""
    for c in commands:
        if (c["device_id"] == device and c["current"] and not c["revoked"] and not c["expired"]
                and c["status"] != "unknown"
                and {p["parameter_id"]: p["rate_hz"] for p in c["parameters"]} == parameters):
            return c
    return None


def request_measurement_change(principal: Principal, vehicle_id, purpose, parameters,
                               device_id=None, expires_in_seconds: int | None = None) -> dict:
    """Validate and queue a change of read items/rates for ONE permitted device.

    ``accepted`` means queued for the device's next pull, never applied. By default it waits
    15 minutes while the device measures the ECU, else up to a day for the next recording
    (recording_start_v1 §3). Refusals that the
    caller can act on are returned (``accepted: false``); identity, scope and malformed
    input raise PlanError."""
    vid = _require(principal, "planner", vehicle_id)
    text = _clean_purpose(purpose)
    requested = _parse_parameters(parameters)
    wanted = _uuid(device_id, "device_id") if device_id is not None else None
    if expires_in_seconds is not None and (type(expires_in_seconds) is not int or not (
            MIN_SECONDS <= expires_in_seconds <= WAITING_SECONDS)):
        raise PlanError("invalid_argument", "expires_in_seconds out of range",
                        {"field": "expires_in_seconds", "min": MIN_SECONDS,
                         "max": WAITING_SECONDS})
    with _connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        _vehicle_exists(db, vid)
        # What can be measured is a property of the device that applies the change.
        device, refusal = _choose_device(db, vid, wanted)
        snapshot_id, entries = _catalog(db, vid, device)
        if refusal and (snapshot_id is None or refusal["reason"] != "no_permitted_device"):
            return refusal     # no list to check against, or possibly another device's
        requested, extra = capacity.plan_rates(requested, entries)
        resolved, problems = validate_parameters(requested, entries)
        problems += extra
        if any(p["severity"] == "error" for p in problems):
            return _refused("validation_failed", problems=problems,
                            suggestions=_suggestions(problems, snapshot_id))
        if any(os.environ.get(f) != "true"
               for f in ("ROMLOGGER_ENABLE_COMMAND_CLAIM", delivery.ENV_FLAG)):
            return _refused("delivery_disabled")
        if refusal:
            return refusal
        if pending_safety_commands(db, vid):
            return _refused("safety_command_pending")
        measuring = delivery.measuring_ecu(db, vid, device)
        keep_waiting = expires_in_seconds is None and not measuring
        if expires_in_seconds is None:
            expires_in_seconds = DEFAULT_SECONDS if measuring else WAITING_SECONDS
        commands = db.execute("""
            SELECT c.command_id, c.device_id, c.plan_revision_id, c.status, c.expires_at,
                   c.expires_at-c.issued_at<make_interval(secs=>%s) AS short,
                   c.expires_at<=now() AS expired, t.state='active' AS current,
                   a.revoked_at IS NOT NULL AS revoked,
                   d.revoked_at IS NULL AS device_active, p.plan_payload->'parameters' AS parameters
            FROM v1_command_requests c
            JOIN v1_tasks t ON t.task_id=c.task_id
            JOIN v1_plan_revisions p ON p.plan_revision_id=c.plan_revision_id
            JOIN v1_approval_scopes a ON a.approval_scope_id=c.approval_scope_id
            JOIN v1_devices d ON d.device_id=c.device_id
            WHERE c.vehicle_id=%s AND c.action=%s
              AND c.status IN ('queued','leased','received','applying','applied_unverified','unknown')
            ORDER BY c.issued_at DESC, c.command_id
        """, (WAITING_SECONDS, vid, ACTION)).fetchall()
        shown = [{k: p[k] for k in ("parameter_id", "name", "unit", "sensor_kind", "rate_hz",
                                    "verified")} for p in resolved]
        warnings = [p for p in problems if p["severity"] == "warning"]
        same = _same_open_request(commands, device,
                                  {p["parameter_id"]: p["rate_hz"] for p in resolved})
        if same and keep_waiting and same["status"] == "queued" and same["short"]:
            same = None     # asked while measuring, stopped since: replace it by one that waits
        if same:
            return _accepted("already_requested", same["plan_revision_id"], same["command_id"],
                             device, same["expires_at"], shown, warnings, not measuring,
                             command_status=same["status"])
        for c in commands:
            facts = {"plan_revision_id": str(c["plan_revision_id"]),
                     "command_id": str(c["command_id"])}
            if (c["status"] in ("leased", "received", "applying") and not c["expired"]
                    and c["device_active"]):
                # Superseding it now would leave the device in an unknown state.
                return _refused("change_in_progress", **facts)
            if c["device_id"] == device and (c["status"] == "unknown" or (
                    c["status"] != "queued" and c["expired"])):
                # claim() hands out nothing until this is settled; queueing would only expire.
                return _refused("device_state_unresolved", **facts)
        # Nothing below can be refused: the previous plan is replaced only from here on.
        task_id, plan_id, content_hash, _ = store_revision(
            db, vid, principal.subject, text, snapshot_id, resolved, problems, expires_in_seconds)
        scope_id, issued, expires, previous = activate(
            db, vid, task_id, plan_id, content_hash, (DIRECT_ACTOR + principal.subject)[:256],
            expires_in_seconds, DIRECT_REASON)
        command_id = insert_apply_command(db, vid, device, task_id, plan_id, scope_id,
                                          issued, expires)
    return _accepted("queued", plan_id, command_id, device, expires, shown, warnings, not measuring,
                     replaced_plan_revision_id=str(previous) if previous else None)


def _accepted(state, plan_id, command_id, device, expires, parameters, warnings, waits, **facts):
    return {"accepted": True, "state": state, "applied": False,
            "message": ("Waiting for the device to fetch the change. It is NOT applied yet; "
                        "check get_plan_status." if state == "queued" else
                        "The same change was already requested and is still open; nothing new was "
                        "queued. Check get_plan_status.")
            + (" The device is not measuring the ECU now: the change waits for the next recording "
               "until expires_at." if waits else ""),
            "waiting_for_recording": waits,
            "plan_revision_id": str(plan_id), "command_id": str(command_id),
            "device_id": str(device), "expires_at": expires.isoformat(),
            "parameters": parameters, "warnings": warnings, **facts}


__all__ = ["request_measurement_change"]
