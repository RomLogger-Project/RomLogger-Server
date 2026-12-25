"""Minimal claim/report extension for apply_measurement_plan (#71).

Safety gate (all required, fail closed):
1. the claim switch and
2. the plan delivery switch are on: one setting in the Web Console, or fixed by the variables
   ``ROMLOGGER_ENABLE_COMMAND_CLAIM`` and ``ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY``
   (product_v1/server_settings.py), and
3. the claiming device has ``plan_delivery_mode='simulated'``, and
4. the command links to a stored measurement plan with an explicit, unrevoked,
   unexpired human approval for that exact content hash.

The names say "simulated" for historical reasons (#71). Since #151 they mean "plan
delivery is permitted": the operator sets the mode per device, and production turns
both flags on with ``ROMLOGGER_PLAN_DELIVERY`` (compose.production.yaml). They never
affect telemetry: measured/synthetic comes only from each record's ``source_kind``.
The only effect of a plan is which items are READ and how often; the device's own
permission, safety gate and user stop always apply on top.
"""
from .. import server_settings

ACTION = "apply_measurement_plan"
ENV_FLAG = "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"
# recording_start_v1 §3.2: a plan is handed out only while ECU values of the device's current
# run keep arriving. A device that is not reading the ECU would refuse it and the plan be lost.
CLAIM_ECU_SECONDS = 30
STATUS_FRESH_SECONDS = 120
# Bounds the search on a busy vehicle; ECU rows are always among the newest while it measures.
RECENT_ROWS = 5000


def ecu_received(db, vehicle_id, device_id, seconds, run_id=None) -> bool:
    """Did an ECU observation of this device (and run) arrive within the last ``seconds``?"""
    return db.execute("""
        SELECT 1 FROM (
          SELECT device_id,run_id,kind,sensor_kind,received_at FROM v1_records
          WHERE vehicle_id=%s ORDER BY ingest_seq DESC LIMIT %s) r
        WHERE r.device_id=%s AND (%s::uuid IS NULL OR r.run_id=%s)
          AND r.kind='observation' AND COALESCE(r.sensor_kind,'ecu')='ecu'
          AND r.received_at>now()-make_interval(secs=>%s) LIMIT 1
    """, (vehicle_id, RECENT_ROWS, device_id, run_id, run_id, seconds)).fetchone() is not None


def measuring_ecu(db, vehicle_id, device_id) -> bool:
    """Is the device recording ECU values now, as far as the Server can tell?"""
    row = db.execute("SELECT state->>'logger_state' AS s FROM v1_device_status WHERE device_id=%s",
                     (device_id,)).fetchone()
    if row and row["s"] in ("stopped", "not_started"):
        return False
    return ecu_received(db, vehicle_id, device_id, STATUS_FRESH_SECONDS)


def ready_for_plan(db, command, run_id) -> bool:
    """May this queued plan be handed out in ``run_id`` (the run of the matching reconcile)?"""
    if run_id is None:
        return False
    plan = db.execute("SELECT plan_payload->'parameters' AS items FROM v1_plan_revisions "
                      "WHERE plan_revision_id=%s", (command["plan_revision_id"],)).fetchone()
    if all(p["sensor_kind"] != "ecu" for p in plan["items"]):
        return True
    return ecu_received(db, command["vehicle_id"], command["device_id"], CLAIM_ECU_SECONDS, run_id)


def plan_delivery_enabled(db, device_id) -> bool:
    if not server_settings.plan_flag(db):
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


def still_deliverable(db, command_id, device_id) -> bool:
    """#150: is this leased apply command still allowed? Same conditions as claim(),
    except the command's own expiry: the device enforces ``expires_at`` itself and
    reports ``expired``; refusing its receipt would only leave the device blocked.
    (An approval never ends before the commands issued under it.)"""
    if (not server_settings.claim_enabled(db)
            or not plan_delivery_enabled(db, device_id)):
        return False
    return db.execute("""
        SELECT 1 FROM v1_command_requests c
        JOIN v1_tasks t ON t.task_id=c.task_id
        JOIN v1_plan_revisions p ON p.plan_revision_id=c.plan_revision_id
        JOIN v1_approval_scopes a ON a.approval_scope_id=c.approval_scope_id
        WHERE c.command_id=%s
          AND t.vehicle_id=c.vehicle_id AND t.state='active'
          AND p.task_id=c.task_id AND a.task_id=c.task_id
          AND a.vehicle_id=c.vehicle_id AND a.revoked_at IS NULL
          AND a.starts_at<=now() AND (a.expires_at>now() OR c.expires_at<=now())
          AND c.action=ANY(a.allowed_actions)
          AND NOT EXISTS (
            SELECT 1 FROM v1_plan_revisions newer
            WHERE newer.task_id=c.task_id AND newer.revision_number>p.revision_number)
          AND """ + APPROVED_PLAN_SQL, (command_id,)).fetchone() is not None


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
