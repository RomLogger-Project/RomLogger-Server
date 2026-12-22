"""State rules shared by the requester side (service) and the device side (delivery)."""

OPEN = ("queued", "held")
REPORT_STATES = ("held", "applied", "rejected", "failed", "expired")
DEVICE_FINAL = ("applied", "rejected", "failed", "expired")

# A request with what is known about the measurement plan it waits for.
SELECT_SQL = """
    SELECT r.*, r.expires_at<=now() AS is_expired,
           plan.command_status AS plan_status, plan.task_state AS plan_task_state
    FROM v1_display_requests r
    LEFT JOIN LATERAL (
      SELECT t.state AS task_state,
             (SELECT CASE WHEN c.status='queued' AND c.expires_at<=now() THEN 'expired'
                          ELSE c.status END
              FROM v1_command_requests c
              WHERE c.plan_revision_id=p.plan_revision_id AND c.device_id=r.device_id
                AND c.action='apply_measurement_plan'
              ORDER BY c.issued_at DESC, c.command_id LIMIT 1) AS command_status
      FROM v1_plan_revisions p JOIN v1_tasks t ON t.task_id=p.task_id
      WHERE p.plan_revision_id=r.after_plan_revision_id
    ) plan ON true
"""


def plan_problem(plan_status, task_state) -> str | None:
    """Why a display linked to this plan can no longer be shown, or None."""
    if plan_status in (None, "failed", "rejected", "expired", "cancelled"):
        return "measurement_not_applied"
    return None if task_state == "active" else "measurement_replaced"


def closing(row) -> tuple[str, str] | None:
    """(status, reason) when the Server must close this open request now, else None."""
    if row["status"] not in OPEN:
        return None
    if row["after_plan_revision_id"] is not None:
        problem = plan_problem(row["plan_status"], row["plan_task_state"])
        if problem:
            return "cancelled", problem
    return ("expired", "expired") if row["is_expired"] else None


def waiting_for_plan(row) -> bool:
    return row["after_plan_revision_id"] is not None and row["plan_status"] != "verified"


def close(db, row, status, reason):
    db.execute("""UPDATE v1_display_requests SET status=%s,status_reason=%s,updated_at=now()
                  WHERE display_request_id=%s""", (status, reason, row["display_request_id"]))
