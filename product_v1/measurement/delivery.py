"""Minimal claim/report extension for apply_measurement_plan (#71).

Safety gate (all required, fail closed):
1. ``ROMLOGGER_ENABLE_COMMAND_CLAIM=true`` (existing global claim switch), and
2. ``ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true``, and
3. the claiming device has ``plan_delivery_mode='simulated'`` (mock client), and
4. the command links to a stored measurement plan with an explicit, unrevoked,
   unexpired human approval for that exact content hash.

There is no switch for a real in-vehicle dynamic plan change.
"""
import os

ACTION = "apply_measurement_plan"
ENV_FLAG = "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"


def plan_delivery_enabled(db, device_id) -> bool:
    if os.environ.get(ENV_FLAG) != "true":
        return False
    row = db.execute("SELECT plan_delivery_mode FROM v1_devices WHERE device_id=%s",
                     (device_id,)).fetchone()
    return bool(row) and row["plan_delivery_mode"] == "simulated"


# SQL fragment: the command's plan revision is a measurement plan approved by a
# human for this approval scope and content hash, and not revoked.
APPROVED_PLAN_SQL = """
    EXISTS (
      SELECT 1 FROM v1_measurement_plans mp
      JOIN v1_plan_decisions pd ON pd.plan_revision_id=mp.plan_revision_id
        AND pd.decision='approved' AND pd.content_hash=mp.content_hash
      WHERE mp.plan_revision_id=c.plan_revision_id
        AND mp.vehicle_id=c.vehicle_id
        AND pd.approval_scope_id=c.approval_scope_id
        AND NOT EXISTS (SELECT 1 FROM v1_plan_decisions rv
                        WHERE rv.plan_revision_id=mp.plan_revision_id
                          AND rv.decision='revoked')
    )
"""


def lease_plan(db, command_row):
    """Return the immutable plan content attached to an apply lease."""
    row = db.execute("""
        SELECT p.plan_payload, m.content_hash FROM v1_plan_revisions p
        JOIN v1_measurement_plans m ON m.plan_revision_id=p.plan_revision_id
        WHERE p.plan_revision_id=%s
    """, (command_row["plan_revision_id"],)).fetchone()
    payload = row["plan_payload"]
    return {
        "schema": payload["schema"],
        "plan_revision_id": payload["plan_revision_id"],
        "content_hash": row["content_hash"],
        "purpose": payload["purpose"],
        "capability_snapshot_id": payload["capability_snapshot_id"],
        "parameters": payload["parameters"],
    }


def observed_profiles(body) -> list[str]:
    """Union of the single (legacy) and multi-revision (#145) observed profile keys,
    single first, without duplicates."""
    out = []
    for value in [body.get("observed_profile_revision_id")] + list(
            body.get("observed_profile_revision_ids") or []):
        if value and value not in out:
            out.append(value)
    return out


def report_problem(db, device, command, body):
    """Extra checks for an apply report. Returns (status, code, message) or None."""
    if command["action"] != ACTION:
        return None
    if body["state"] in ("applied_unverified", "verified"):
        single = body.get("observed_profile_revision_id")
        many = body.get("observed_profile_revision_ids")
        if not single and not many:
            return (422, "OBSERVED_PROFILE_REQUIRED",
                    "Applied measurement plan report must name the observed profile")
        if many is not None:
            if len(set(many)) != len(many):
                return (422, "OBSERVED_PROFILE_SENSOR_DUPLICATE",
                        "Observed profile revisions must not repeat")
            if single and single not in many:
                return (422, "OBSERVED_PROFILE_MISMATCH",
                        "observed_profile_revision_id must be one of observed_profile_revision_ids")
        ids = observed_profiles(body)
        rows = db.execute("""SELECT profile_revision_id,
                COALESCE(payload->>'sensor_kind','ecu') AS sensor_kind
            FROM v1_profile_revisions
            WHERE profile_revision_id=ANY(%s::uuid[]) AND device_id=%s AND vehicle_id=%s""",
                          (ids, device["device_id"], device["vehicle_id"])).fetchall()
        if len(rows) != len(ids):
            return (422, "UNKNOWN_PROFILE_REVISION",
                    "Observed profile revision is not registered for this device")
        kinds = [r["sensor_kind"] for r in rows]
        if len(set(kinds)) != len(kinds):
            return (422, "OBSERVED_PROFILE_SENSOR_DUPLICATE",
                    "At most one observed profile revision per sensor_kind")
    return None
