"""Shared persistence steps for making a stored plan deliverable. No authorization here.

Used by ``approval`` (manual approval) and ``direct`` (M3.1 direct change request). Both
hold the vehicle row lock and have authorized and validated the request before calling.
"""
from datetime import timedelta
from uuid import uuid4

from .errors import PlanError
from .service import _now

ACTION = "apply_measurement_plan"
# Making a plan current must not take away the non-actuating safety controls of the
# vehicle's active task (suspend_ai_changes; restore_basic_logging is included for when
# it becomes deliverable). Delivery is still restricted by commands.DELIVERABLE_ACTIONS.
APPROVED_ACTIONS = [ACTION, "suspend_ai_changes", "restore_basic_logging"]
OPEN_STATUSES = ["queued", "leased", "received", "applying", "applied_unverified", "unknown"]
COMMAND_MAX_SECONDS = 3600
# A direct change may wait for the next recording (recording_start_v1 §3).
WAITING_SECONDS = 86400


def pending_safety_commands(db, vid) -> list[dict]:
    """Unresolved non-apply commands of the vehicle's active task."""
    return db.execute("""
        SELECT c.command_id, c.action, c.status FROM v1_command_requests c
        JOIN v1_tasks t ON t.task_id=c.task_id
        WHERE t.vehicle_id=%s AND t.state='active' AND c.action<>%s AND c.status=ANY(%s)
        ORDER BY c.issued_at, c.command_id
    """, (vid, ACTION, OPEN_STATUSES)).fetchall()


def activate(db, vid, task_id, plan_id, content_hash, actor, seconds, reason):
    """Make the plan the vehicle's current one. Returns (scope_id, starts, expires, previous)."""
    previous = db.execute("""
        SELECT t.task_id, (SELECT p.plan_revision_id FROM v1_plan_revisions p
                           WHERE p.task_id=t.task_id
                           ORDER BY revision_number DESC LIMIT 1) AS plan_revision_id
        FROM v1_tasks t WHERE t.vehicle_id=%s AND t.state='active'
    """, (vid,)).fetchone()
    if previous:
        pending = pending_safety_commands(db, vid)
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
    # Waiting deliveries of older plans can no longer be claimed; say so.
    db.execute("""UPDATE v1_command_requests SET status='cancelled',updated_at=now()
        WHERE vehicle_id=%s AND action=%s AND status='queued'""", (vid, ACTION))
    db.execute("UPDATE v1_tasks SET state='active' WHERE task_id=%s", (task_id,))
    scope_id, now = uuid4(), _now()
    expires = now + timedelta(seconds=seconds)
    db.execute("""INSERT INTO v1_approval_scopes
        (approval_scope_id,task_id,vehicle_id,approved_by,allowed_actions,starts_at,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (scope_id, task_id, vid, actor, APPROVED_ACTIONS, now, expires))
    db.execute("""INSERT INTO v1_plan_decisions
        (decision_id,plan_revision_id,decision,decided_by,approval_scope_id,content_hash,reason)
        VALUES (%s,%s,'approved',%s,%s,%s,%s)""",
               (uuid4(), plan_id, actor, scope_id, content_hash, reason))
    return scope_id, now, expires, (previous["plan_revision_id"] if previous else None)


def insert_apply_command(db, vid, device_id, task_id, plan_id, scope_id, issued, expires,
                         expected_profile_revision_id=None):
    command_id = uuid4()
    db.execute("""INSERT INTO v1_command_requests
        (command_id,vehicle_id,device_id,task_id,plan_revision_id,approval_scope_id,
         action,expected_profile_revision_id,issued_at,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (command_id, vid, device_id, task_id, plan_id, scope_id, ACTION,
                expected_profile_revision_id, issued, expires))
    return command_id
