"""Explicit human approval and command issuance for measurement plans.

NOT exported to the product MCP (contract §2/§4): reached only through the
management CLI ``python -m product_v1.measurement.cli`` and the owner-only
management API (``product_v1.admin_api.routers.plans``, W4-A). Each function requires
a Principal with the ``approver`` (or ``admin`` for device flags) role, and
approval requires the operator to restate the plan's content hash prefix so that
neither natural language nor an AI suggestion alone can approve a plan.

Nothing here contacts a vehicle. Issued ``apply_measurement_plan`` commands are
only deliverable to devices the operator permitted (``plan_delivery_mode='simulated'``;
historical name) while ``ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true`` (see delivery.py).
"""
from datetime import timedelta
from uuid import uuid4

from ..principal import Principal
from .errors import PlanError
from .service import (_connect, _now, _uuid, LIMITS, _catalog, decisions, load_plan,
                      plan_state, validate_parameters)

ACTION = "apply_measurement_plan"
# A measurement approval must not take away the non-actuating safety controls
# of the vehicle's active task (suspend_ai_changes; restore_basic_logging is
# included for when it becomes deliverable). Delivery is still restricted by
# commands.DELIVERABLE_ACTIONS / simulated-only gates.
APPROVED_ACTIONS = [ACTION, "suspend_ai_changes", "restore_basic_logging"]
OPEN_STATUSES = ["queued", "leased", "received", "applying", "applied_unverified", "unknown"]
MIN_CONFIRM = 12
APPROVAL_MAX_SECONDS = 24 * 3600
COMMAND_MAX_SECONDS = 3600


def _actor(principal, role, vehicle_id):
    if not isinstance(principal, Principal) or not principal.has_role(role):
        raise PlanError("forbidden", "Role not permitted")
    if vehicle_id is not None and not principal.may_access(vehicle_id):
        raise PlanError("not_found", "Plan revision not found")
    return principal.subject[:256]


def _plan_vehicle(db, plan_id):
    row = db.execute("SELECT vehicle_id FROM v1_measurement_plans WHERE plan_revision_id=%s",
                     (plan_id,)).fetchone()
    if row is None:
        raise PlanError("not_found", "Plan revision not found")
    return row["vehicle_id"]


def _lock(db, plan_id, principal, role):
    _actor(principal, role, None)       # role first: no existence oracle for non-approvers
    vid = _plan_vehicle(db, plan_id)
    actor = _actor(principal, role, vid)
    db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
    row = load_plan(db, plan_id, vid)
    return vid, actor, row


def approve_plan(principal: Principal, plan_revision_id, confirm_hash: str,
                 approval_seconds: int = 3600, accept_unverified: bool = False,
                 reason: str | None = None) -> dict:
    """Approve exactly one plan revision. Re-validates against current capability."""
    pid = _uuid(plan_revision_id, "plan_revision_id")
    if type(approval_seconds) is not int or not 60 <= approval_seconds <= APPROVAL_MAX_SECONDS:
        raise PlanError("invalid_argument", "approval_seconds out of range",
                        {"field": "approval_seconds"})
    with _connect() as db:
        vid, actor, row = _lock(db, pid, principal, "approver")
        if (not isinstance(confirm_hash, str) or len(confirm_hash) < MIN_CONFIRM
                or not row["content_hash"].startswith(confirm_hash.lower())):
            raise PlanError("invalid_argument",
                            "Confirmation must restate the plan content hash prefix",
                            {"field": "confirm_hash", "min_length": MIN_CONFIRM})
        state, _ = plan_state(row, decisions(db, pid))
        if state != "draft":
            raise PlanError("conflict", "Only a current, unexpired draft can be approved",
                            {"state": state})
        if not row["validation_ok"]:
            raise PlanError("conflict", "Draft failed validation", {"state": state})
        # Capabilities may have changed since the draft: validate again now.
        _, entries = _catalog(db, vid)
        requested = [{"parameter_id": p["parameter_id"], "rate_hz": p["rate_hz"]}
                     for p in row["plan_payload"]["parameters"]]
        _, problems = validate_parameters(requested, entries)
        errors = [p for p in problems if p["severity"] == "error"]
        if errors:
            raise PlanError("conflict", "Plan no longer valid for current capabilities",
                            {"problems": errors})
        unverified = [p["parameter_id"] for p in problems
                      if p["code"] == "UNVERIFIED_CAPABILITY"]
        if unverified and not accept_unverified:
            raise PlanError("conflict", "Plan includes unverified capabilities",
                            {"unverified_parameter_ids": unverified})
        previous = db.execute("""
            SELECT t.task_id, (SELECT p.plan_revision_id FROM v1_plan_revisions p
                               WHERE p.task_id=t.task_id
                               ORDER BY revision_number DESC LIMIT 1) AS plan_revision_id
            FROM v1_tasks t WHERE t.vehicle_id=%s AND t.state='active'
        """, (vid,)).fetchone()
        if previous:
            pending = db.execute("""SELECT command_id, action, status FROM v1_command_requests
                WHERE task_id=%s AND action<>%s AND status=ANY(%s)
                ORDER BY issued_at, command_id""",
                                 (previous["task_id"], ACTION, OPEN_STATUSES)).fetchall()
            if pending:
                # Never silently strand a safety command of the current task.
                raise PlanError("conflict",
                                "Active task has unresolved safety commands; resolve them first",
                                {"commands": [{"command_id": str(r["command_id"]),
                                               "action": r["action"], "status": r["status"]}
                                              for r in pending]})
            # The previously active plan is superseded on the Server. Already
            # leased commands of it are invalidated as UNKNOWN by claim();
            # the device keeps its current configuration until it applies the new one.
            db.execute("UPDATE v1_tasks SET state='completed' WHERE task_id=%s",
                       (previous["task_id"],))
        db.execute("UPDATE v1_tasks SET state='active' WHERE task_id=%s", (row["task_id"],))
        scope_id, now = uuid4(), _now()
        expires = now + timedelta(seconds=approval_seconds)
        db.execute("""INSERT INTO v1_approval_scopes
            (approval_scope_id,task_id,vehicle_id,approved_by,allowed_actions,starts_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (scope_id, row["task_id"], vid, actor, APPROVED_ACTIONS, now, expires))
        db.execute("""INSERT INTO v1_plan_decisions
            (decision_id,plan_revision_id,decision,decided_by,approval_scope_id,content_hash,reason)
            VALUES (%s,%s,'approved',%s,%s,%s,%s)""",
                   (uuid4(), pid, actor, scope_id, row["content_hash"], reason))
    return {"plan_revision_id": str(pid), "state": "approved",
            "approval_scope_id": str(scope_id), "expires_at": expires.isoformat(),
            "accepted_unverified_parameter_ids": unverified,
            "previous_plan_revision_id": (str(previous["plan_revision_id"])
                                          if previous and previous["plan_revision_id"]
                                          else None)}


def reject_plan(principal: Principal, plan_revision_id, reason: str | None = None) -> dict:
    pid = _uuid(plan_revision_id, "plan_revision_id")
    with _connect() as db:
        _, actor, row = _lock(db, pid, principal, "approver")
        state, _ = plan_state(row, decisions(db, pid))
        if state not in ("draft", "expired") or decisions(db, pid).get("approved"):
            raise PlanError("conflict", "Plan cannot be rejected in this state",
                            {"state": state})
        db.execute("""INSERT INTO v1_plan_decisions
            (decision_id,plan_revision_id,decision,decided_by,content_hash,reason)
            VALUES (%s,%s,'rejected',%s,%s,%s)""",
                   (uuid4(), pid, actor, row["content_hash"], reason))
        if row["task_state"] == "draft" and row["revision_number"] == row["latest_revision"]:
            db.execute("UPDATE v1_tasks SET state='cancelled' WHERE task_id=%s",
                       (row["task_id"],))
    return {"plan_revision_id": str(pid), "state": "rejected"}


def revoke_approval(principal: Principal, plan_revision_id, reason: str | None = None) -> dict:
    """Revoke an approval. Leased commands become UNKNOWN on the next claim,
    queued commands are cancelled. Never asserts the device did not act."""
    pid = _uuid(plan_revision_id, "plan_revision_id")
    with _connect() as db:
        _, actor, row = _lock(db, pid, principal, "approver")
        decided = decisions(db, pid)
        approved = decided.get("approved")
        if not approved or decided.get("revoked"):
            raise PlanError("conflict", "No active approval to revoke")
        db.execute("""UPDATE v1_approval_scopes SET revoked_at=now()
            WHERE approval_scope_id=%s AND revoked_at IS NULL""",
                   (approved["approval_scope_id"],))
        db.execute("""INSERT INTO v1_plan_decisions
            (decision_id,plan_revision_id,decision,decided_by,approval_scope_id,content_hash,reason)
            VALUES (%s,%s,'revoked',%s,%s,%s,%s)""",
                   (uuid4(), pid, actor, approved["approval_scope_id"],
                    row["content_hash"], reason))
        cancelled = db.execute("""UPDATE v1_command_requests SET status='cancelled',updated_at=now()
            WHERE plan_revision_id=%s AND status='queued' RETURNING command_id""",
                               (pid,)).fetchall()
    return {"plan_revision_id": str(pid), "state": "revoked",
            "cancelled_command_ids": [str(r["command_id"]) for r in cancelled]}


def issue_apply_command(principal: Principal, plan_revision_id, device_id,
                        expires_in_seconds: int = 900,
                        expected_profile_revision_id=None) -> dict:
    """Queue ONE apply_measurement_plan command for one device of the vehicle."""
    pid = _uuid(plan_revision_id, "plan_revision_id")
    did = _uuid(device_id, "device_id")
    expected = (_uuid(expected_profile_revision_id, "expected_profile_revision_id")
                if expected_profile_revision_id is not None else None)
    if type(expires_in_seconds) is not int or not 30 <= expires_in_seconds <= COMMAND_MAX_SECONDS:
        raise PlanError("invalid_argument", "expires_in_seconds out of range",
                        {"field": "expires_in_seconds"})
    with _connect() as db:
        vid, _, row = _lock(db, pid, principal, "approver")
        decided = decisions(db, pid)
        state, _ = plan_state(row, decided)
        if state != "approved":
            raise PlanError("conflict", "Plan is not currently approved", {"state": state})
        approved = decided["approved"]
        device = db.execute("""SELECT device_id,plan_delivery_mode FROM v1_devices
            WHERE device_id=%s AND vehicle_id=%s AND revoked_at IS NULL""",
                            (did, vid)).fetchone()
        if device is None:
            raise PlanError("not_found", "Device not found for this vehicle",
                            {"field": "device_id"})
        if device["plan_delivery_mode"] != "simulated":
            # Never queue a plan for a device without permission, even if it could only
            # be delivered after someone later flips the mode.
            raise PlanError("conflict", "Plan delivery is not permitted for this device",
                            {"field": "device_id"})
        if expected is not None and not db.execute("""SELECT 1 FROM v1_profile_revisions
                WHERE profile_revision_id=%s AND device_id=%s""", (expected, did)).fetchone():
            raise PlanError("not_found", "Expected profile revision not found",
                            {"field": "expected_profile_revision_id"})
        # Never handed to a device and past its expiry: closed, so the still approved
        # plan can be issued again (#151). A command that was ever leased stays open.
        db.execute("""UPDATE v1_command_requests SET status='expired',updated_at=now()
            WHERE plan_revision_id=%s AND device_id=%s AND status='queued'
              AND lease_until IS NULL AND expires_at<=now()""", (pid, did))
        open_cmd = db.execute("""SELECT command_id FROM v1_command_requests
            WHERE plan_revision_id=%s AND device_id=%s AND status NOT IN
              ('rejected','failed','expired','cancelled') LIMIT 1""", (pid, did)).fetchone()
        if open_cmd:
            # One delivery per plan and device; a repeat needs explicit resolution.
            raise PlanError("conflict", "A command for this plan and device already exists",
                            {"command_id": str(open_cmd["command_id"])})
        now = _now()
        expires = min(now + timedelta(seconds=expires_in_seconds), approved["expires_at"])
        if expires <= now:
            raise PlanError("conflict", "Approval expired")
        command_id = uuid4()
        db.execute("""INSERT INTO v1_command_requests
            (command_id,vehicle_id,device_id,task_id,plan_revision_id,approval_scope_id,
             action,expected_profile_revision_id,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (command_id, vid, did, row["task_id"], pid, approved["approval_scope_id"],
                    ACTION, expected, now, expires))
    return {"command_id": str(command_id), "plan_revision_id": str(pid),
            "device_id": str(did), "status": "queued", "expires_at": expires.isoformat()}


def set_device_delivery_mode(principal: Principal, device_id, simulated: bool) -> dict:
    """admin: permit (True) or withdraw (False) plan delivery for ONE device.
    The stored value 'simulated' is a historical name; it does not mark data synthetic."""
    did = _uuid(device_id, "device_id")
    with _connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_devices WHERE device_id=%s",
                         (did,)).fetchone()
        if row is None:
            raise PlanError("not_found", "Device not found")
        _actor(principal, "admin", row["vehicle_id"])
        db.execute("UPDATE v1_devices SET plan_delivery_mode=%s WHERE device_id=%s",
                   ("simulated" if simulated else None, did))
    return {"device_id": str(did), "plan_delivery_mode": "simulated" if simulated else None}


def show_plan(principal: Principal, plan_revision_id) -> dict:
    """Human-readable review data, including the hash prefix needed to approve."""
    pid = _uuid(plan_revision_id, "plan_revision_id")
    _actor(principal, "approver", None)
    with _connect() as db:
        vid = _plan_vehicle(db, pid)
    _actor(principal, "approver", vid)
    from .service import get_plan_status
    status = get_plan_status(Principal(principal.subject, frozenset({"reader"}),
                                       frozenset({vid})), vid, pid)
    status["vehicle_id"] = str(vid)
    status["confirm_hash"] = status["content_hash"][:MIN_CONFIRM]
    return status


__all__ = ["approve_plan", "reject_plan", "revoke_approval", "issue_apply_command",
           "set_device_delivery_mode", "show_plan"]


RESOLVABLE = ("failed", "cancelled")
# unknown: always. In-progress states only once the command has EXPIRED, i.e. the
# device went silent mid-application (#147 review P1). A command that is still
# within its validity window is never touched, so a normally progressing apply is
# neither closed nor re-delivered.
STALLED = ("received", "applying", "applied_unverified")
REASON_MAX = 500


def resolve_unknown_command(principal: Principal, command_id, resolved_status: str,
                            reason: str, device_state_checked: bool) -> dict:
    """Close an UNKNOWN (or expired, silently stalled) command as failed/cancelled
    after the operator checked the device.

    M3 #144 / #147 review P1. ``unknown`` can always be resolved; ``received`` /
    ``applying`` / ``applied_unverified`` only after the command's ``expires_at``
    (the device stopped reporting). Never marks success, never re-issues or
    replays anything.
    Serialized with device reports by the same vehicle row lock, so a late device
    report either lands first (the command is no longer unknown -> conflict here)
    or after (terminal state -> a report of a DIFFERENT state gets
    COMMAND_STATE_CONFLICT; one repeating the same terminal state is only kept
    as an audit report and changes nothing).
    """
    _actor(principal, "approver", None)   # role first: no existence oracle
    cid = _uuid(command_id, "command_id")
    if resolved_status not in RESOLVABLE:
        raise PlanError("invalid_argument", "Resolution must be failed or cancelled",
                        {"field": "resolved_status", "allowed": list(RESOLVABLE)})
    if device_state_checked is not True:
        raise PlanError("invalid_argument",
                        "Confirm that the device's actual state was checked",
                        {"field": "device_state_checked"})
    text = " ".join(reason.split()) if isinstance(reason, str) else ""
    if not 1 <= len(text) <= REASON_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise PlanError("invalid_argument", "Reason must be 1-500 printable characters",
                        {"field": "reason"})
    with _connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_command_requests WHERE command_id=%s",
                         (cid,)).fetchone()
        if row is None or not principal.may_access(row["vehicle_id"]):
            raise PlanError("not_found", "Command not found")
        vid = row["vehicle_id"]
        actor = principal.subject[:256]
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        cmd = db.execute("""SELECT command_id,device_id,action,status,plan_revision_id,
                   expires_at<=now() AS expired
            FROM v1_command_requests WHERE command_id=%s FOR UPDATE""", (cid,)).fetchone()
        previous = cmd["status"]
        if not (previous == "unknown" or (previous in STALLED and cmd["expired"])):
            raise PlanError("conflict", "Only an unknown command, or an expired one stalled "
                            "in received/applying/applied_unverified, can be resolved",
                            {"status": previous, "expired": cmd["expired"]})
        db.execute("""INSERT INTO v1_command_resolutions
            (command_id,vehicle_id,device_id,previous_status,resolved_status,reason,
             device_state_checked,resolved_by) VALUES (%s,%s,%s,%s,%s,%s,true,%s)""",
                   (cid, vid, cmd["device_id"], previous, resolved_status, text, actor))
        db.execute("""UPDATE v1_command_requests SET status=%s,updated_at=now()
            WHERE command_id=%s AND status=%s""", (resolved_status, cid, previous))
    return {"command_id": str(cid), "action": cmd["action"],
            "device_id": str(cmd["device_id"]), "previous_status": previous,
            "status": resolved_status, "resolved_by": actor, "replayed": False}
