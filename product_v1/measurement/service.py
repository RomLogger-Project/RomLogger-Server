"""Measurement plan service: plannable parameters, immutable drafts, status.

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §4 and
docs/interfaces/measurement_plan_v1.md. psycopg only (no MCP/FastAPI imports).

The functions here never make a plan deliverable: a draft stays a draft until someone
approves it (``.approval``). The one function that validates AND queues a change in a
single request is ``.direct.request_measurement_change`` (M3.1 #154).
"""
from datetime import datetime, timedelta, timezone
from math import isfinite
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .. import sensors, store
from ..principal import Principal
from .delivery import measuring_ecu
from .errors import PlanError

PAYLOAD_SCHEMA = "romlogger.measurement_plan.v1"

# Server-side planning limits. The ECU limits are the ones of the Android app from rc.4 on
# (ProfileLimits). Every device still enforces its own: older apps and the Windows Agent refuse
# more than 20 ECU items and keep measuring as before.
LIMITS = {
    "max_parameters": 64,          # ECU (K-Line) parameters per plan
    "max_rate_hz": 20.0,           # highest per-parameter rate accepted for ECU
    "max_total_parameters": 64 + sum(len(sensors.CATALOG[k]) for k in ("gnss", "imu")),
    "per_sensor": {
        "ecu": {"max_parameters": 64, "max_rate_hz": 20.0},
        "gnss": {"max_parameters": len(sensors.CATALOG["gnss"]), "max_rate_hz": 10.0},
        "imu": {"max_parameters": len(sensors.CATALOG["imu"]), "max_rate_hz": 50.0},
    },
    "min_draft_seconds": 60,
    "max_draft_seconds": 7 * 24 * 3600,
}
PLAN_REQUEST_HARD_MAX = 200    # structurally reject (not stored) above this
PURPOSE_MAX = 500


def _now():
    return datetime.now(timezone.utc)


def _uuid(value, field):
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise PlanError("invalid_argument", "Invalid identifier", {"field": field}) from None


def _require(principal: Principal, role: str, vehicle_id) -> UUID:
    if not isinstance(principal, Principal):
        raise PlanError("forbidden", "Caller identity required")
    vid = _uuid(vehicle_id, "vehicle_id")
    if not principal.may_access(vid):
        # Indistinguishable from a non-existent vehicle.
        raise PlanError("not_found", "Vehicle not found")
    if not principal.has_role(role) and not (role == "reader" and (
            principal.has_role("planner") or principal.has_role("approver"))):
        raise PlanError("forbidden", "Role not permitted")
    return vid


def _connect():
    try:
        return store.connect()
    except psycopg.OperationalError:
        raise PlanError("unavailable", "Plan storage unavailable") from None


def _vehicle_exists(db, vid):
    if not db.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s", (vid,)).fetchone():
        raise PlanError("not_found", "Vehicle not found")


def _catalog(db, vid, device_id=None):
    """Return (snapshot_id|None, {parameter_id: entry}) for the target device's own list."""
    snap = store.current_capability_snapshot(db, vid, device_id)
    entries = {}
    if snap:
        for row in db.execute("""
            SELECT parameter_id,name,unit,availability FROM v1_capability_parameters
            WHERE snapshot_id=%s ORDER BY parameter_id
        """, (snap,)).fetchall():
            if row["parameter_id"].startswith(sensors.RESERVED_PREFIXES):
                continue  # GNSS/IMU are never ECU capabilities
            entries[row["parameter_id"]] = {
                "parameter_id": row["parameter_id"], "name": row["name"],
                "unit": row["unit"], "sensor_kind": "ecu",
                "availability": row["availability"],
                "verified": row["availability"] == "verified_readable",
                "max_rate_hz": LIMITS["per_sensor"]["ecu"]["max_rate_hz"],
            }
    for kind in ("gnss", "imu"):
        for pid, spec in sensors.CATALOG[kind].items():
            # Optional Android sensors: defined by the fixed #68 catalog, but the
            # Server has no evidence the device provides them -> unverified.
            entries[pid] = {
                "parameter_id": pid, "name": pid, "unit": spec[0], "sensor_kind": kind,
                "availability": "defined", "verified": False,
                "max_rate_hz": LIMITS["per_sensor"][kind]["max_rate_hz"],
            }
    return snap, entries


def _public_limits():
    return {k: LIMITS[k] for k in ("max_parameters", "max_rate_hz",
                                   "max_total_parameters", "per_sensor")}


def list_plannable_parameters(principal: Principal, vehicle_id, sensor_kind=None) -> dict:
    vid = _require(principal, "reader", vehicle_id)
    if sensor_kind is not None and sensor_kind not in sensors.SENSOR_KINDS:
        raise PlanError("invalid_argument", "Unknown sensor kind", {"field": "sensor_kind"})
    with _connect() as db:
        _vehicle_exists(db, vid)
        snapshot_id, entries = _catalog(db, vid)
    params = [e for e in entries.values()
              if sensor_kind is None or e["sensor_kind"] == sensor_kind]
    params.sort(key=lambda e: (("ecu", "gnss", "imu").index(e["sensor_kind"]),
                               e["parameter_id"]))
    return {"parameters": params, "limits": _public_limits(),
            "capability_snapshot_id": str(snapshot_id) if snapshot_id else None}


def _clean_purpose(purpose):
    if not isinstance(purpose, str):
        raise PlanError("invalid_argument", "Purpose required", {"field": "purpose"})
    text = " ".join(purpose.split())
    if not text or len(text) > PURPOSE_MAX:
        raise PlanError("invalid_argument", "Purpose must be 1-500 characters",
                        {"field": "purpose"})
    return text


def _parse_parameters(parameters):
    if not isinstance(parameters, list) or not parameters:
        raise PlanError("invalid_argument", "At least one parameter required",
                        {"field": "parameters"})
    if len(parameters) > PLAN_REQUEST_HARD_MAX:
        raise PlanError("limit_exceeded", "Too many parameters", {"field": "parameters"})
    out, seen = [], set()
    for i, item in enumerate(parameters):
        if not isinstance(item, dict) or set(item) - {"parameter_id", "rate_hz"}:
            raise PlanError("invalid_argument", "Invalid parameter entry",
                            {"field": f"parameters[{i}]"})
        pid = item.get("parameter_id")
        if not isinstance(pid, str) or not 1 <= len(pid) <= 120:
            raise PlanError("invalid_argument", "Invalid parameter_id",
                            {"field": f"parameters[{i}].parameter_id"})
        rate = item.get("rate_hz")
        if rate is not None and (type(rate) not in (int, float) or not isfinite(rate)
                                 or rate <= 0):
            raise PlanError("invalid_argument", "rate_hz must be a positive number or null",
                            {"field": f"parameters[{i}].rate_hz"})
        if pid in seen:
            raise PlanError("invalid_argument", "Repeated parameter_id",
                            {"field": f"parameters[{i}].parameter_id"})
        seen.add(pid)
        out.append({"parameter_id": pid, "rate_hz": float(rate) if rate is not None else None})
    return out


def validate_parameters(requested, entries):
    """Return (resolved_parameters, problems). Problem severity: error|warning."""
    problems, resolved, counts = [], [], {"ecu": 0, "gnss": 0, "imu": 0}
    for item in requested:
        pid, rate = item["parameter_id"], item["rate_hz"]
        entry = entries.get(pid)
        if entry is None:
            problems.append({"severity": "error", "code": "UNKNOWN_PARAMETER",
                             "parameter_id": pid})
            continue
        kind = entry["sensor_kind"]
        counts[kind] += 1
        if entry["availability"] == "unsupported":
            problems.append({"severity": "error", "code": "UNSUPPORTED_PARAMETER",
                             "parameter_id": pid})
        elif not entry["verified"]:
            problems.append({"severity": "warning", "code": "UNVERIFIED_CAPABILITY",
                             "parameter_id": pid, "availability": entry["availability"]})
        cap = LIMITS["per_sensor"][kind]["max_rate_hz"]
        if rate is not None and rate > cap:
            problems.append({"severity": "error", "code": "RATE_TOO_HIGH",
                             "parameter_id": pid, "max_rate_hz": cap})
        resolved.append({"parameter_id": pid, "name": entry["name"], "unit": entry["unit"],
                         "sensor_kind": kind, "rate_hz": rate,
                         "availability": entry["availability"],
                         "verified": entry["verified"]})
    for kind, n in counts.items():
        cap = LIMITS["per_sensor"][kind]["max_parameters"]
        if n > cap:
            problems.append({"severity": "error", "code": "TOO_MANY_PARAMETERS",
                             "sensor_kind": kind, "count": n, "max_parameters": cap})
    if len(requested) > LIMITS["max_total_parameters"]:
        problems.append({"severity": "error", "code": "TOO_MANY_PARAMETERS",
                         "sensor_kind": None, "count": len(requested),
                         "max_parameters": LIMITS["max_total_parameters"]})
    return resolved, problems


def store_revision(db, vid, subject, purpose, snapshot_id, resolved, problems, expires_in_seconds,
                   base=None, task_id=None, revision_number=1):
    """Insert one immutable plan revision (state draft) in the caller's transaction."""
    if task_id is None:
        task_id = uuid4()
        db.execute("INSERT INTO v1_tasks(task_id,vehicle_id,state) VALUES (%s,%s,'draft')",
                   (task_id, vid))
    plan_id = uuid4()
    payload = {
        "schema": PAYLOAD_SCHEMA,
        "plan_revision_id": str(plan_id), "task_id": str(task_id),
        "vehicle_id": str(vid), "revision_number": revision_number,
        "base_plan_revision_id": str(base) if base else None,
        "capability_snapshot_id": str(snapshot_id) if snapshot_id else None,
        "purpose": purpose,
        "parameters": [{k: p[k] for k in ("parameter_id", "name", "unit",
                                          "sensor_kind", "rate_hz")}
                       for p in resolved],
    }
    content_hash = store.digest(payload)
    validation = {"ok": not any(p["severity"] == "error" for p in problems),
                  "problems": problems}
    db.execute("""INSERT INTO v1_plan_revisions
        (plan_revision_id,task_id,revision_number,plan_payload) VALUES (%s,%s,%s,%s)""",
               (plan_id, task_id, revision_number, Jsonb(payload)))
    db.execute("""INSERT INTO v1_measurement_plans
        (plan_revision_id,task_id,vehicle_id,base_plan_revision_id,capability_snapshot_id,
         created_by,purpose,content_hash,validation,validation_ok,draft_expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()+make_interval(secs=>%s))""",
               (plan_id, task_id, vid, base, snapshot_id, subject[:256], purpose,
                content_hash, Jsonb(validation), validation["ok"], expires_in_seconds))
    return task_id, plan_id, content_hash, validation


def create_plan_draft(principal: Principal, vehicle_id, purpose, parameters,
                      base_plan_revision_id=None, expires_in_seconds=None) -> dict:
    """Store an immutable plan revision as a DRAFT. Never approves or delivers."""
    vid = _require(principal, "planner", vehicle_id)
    text = _clean_purpose(purpose)
    requested = _parse_parameters(parameters)
    if type(expires_in_seconds) is not int or not (
            LIMITS["min_draft_seconds"] <= expires_in_seconds <= LIMITS["max_draft_seconds"]):
        raise PlanError("invalid_argument", "expires_in_seconds out of range",
                        {"field": "expires_in_seconds",
                         "min": LIMITS["min_draft_seconds"],
                         "max": LIMITS["max_draft_seconds"]})
    base = (_uuid(base_plan_revision_id, "base_plan_revision_id")
            if base_plan_revision_id is not None else None)
    with _connect() as db:
        db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vid,))
        _vehicle_exists(db, vid)
        task_id, revision_number = None, 1
        if base is not None:
            row = db.execute("""
                SELECT p.task_id, t.state, m.plan_revision_id AS measured,
                       (SELECT max(revision_number) FROM v1_plan_revisions x
                        WHERE x.task_id=p.task_id) AS latest
                FROM v1_plan_revisions p JOIN v1_tasks t ON t.task_id=p.task_id
                LEFT JOIN v1_measurement_plans m ON m.plan_revision_id=p.plan_revision_id
                WHERE p.plan_revision_id=%s AND t.vehicle_id=%s
            """, (base, vid)).fetchone()
            if row is None or row["measured"] is None:
                raise PlanError("not_found", "Base plan revision not found",
                                {"field": "base_plan_revision_id"})
            if row["state"] == "draft":
                # Re-draft inside the same unapproved task: new immutable revision.
                task_id, revision_number = row["task_id"], row["latest"] + 1
            # An active/completed base keeps running untouched; the new draft is a
            # separate task, so an unapproved draft never supersedes the current plan.
        snapshot_id, entries = _catalog(db, vid)
        resolved, problems = validate_parameters(requested, entries)
        task_id, plan_id, content_hash, validation = store_revision(
            db, vid, principal.subject, text, snapshot_id, resolved, problems,
            expires_in_seconds, base, task_id, revision_number)
    return {"task_id": str(task_id), "plan_revision_id": str(plan_id),
            "revision_number": revision_number, "state": "draft",
            "content_hash": content_hash, "validation": validation,
            "approval": {"required": True, "state": "pending"}}


# ---------------------------------------------------------------- status

def load_plan(db, plan_id, vid=None):
    row = db.execute("""
        SELECT m.*, p.revision_number, p.plan_payload, t.state AS task_state,
          (SELECT max(revision_number) FROM v1_plan_revisions x
           WHERE x.task_id=m.task_id) AS latest_revision
        FROM v1_measurement_plans m
        JOIN v1_plan_revisions p ON p.plan_revision_id=m.plan_revision_id
        JOIN v1_tasks t ON t.task_id=m.task_id
        WHERE m.plan_revision_id=%s
    """, (plan_id,)).fetchone()
    if row is None or (vid is not None and row["vehicle_id"] != vid):
        raise PlanError("not_found", "Plan revision not found")
    return row


def decisions(db, plan_id):
    rows = db.execute("""
        SELECT d.decision, d.approval_scope_id, d.decided_at, d.decided_by, d.content_hash,
               a.starts_at, a.expires_at, a.revoked_at
        FROM v1_plan_decisions d
        LEFT JOIN v1_approval_scopes a ON a.approval_scope_id=d.approval_scope_id
        WHERE d.plan_revision_id=%s ORDER BY d.decided_at, d.decision_id
    """, (plan_id,)).fetchall()
    return {r["decision"]: r for r in rows}


def plan_state(row, decided, now=None):
    """Derive (plan_state, approval_state). Pure function of stored facts."""
    now = now or _now()
    approved, rejected = decided.get("approved"), decided.get("rejected")
    superseded = row["revision_number"] < row["latest_revision"]
    if rejected:
        return "rejected", "rejected"
    if approved:
        if decided.get("revoked") or approved["revoked_at"] is not None:
            return "revoked", "revoked"
        if approved["expires_at"] <= now:
            return "expired", "expired"
        if row["task_state"] != "active":
            return "superseded", "approved"
        return "approved", "approved"
    if superseded:
        return "superseded", "pending"
    if row["task_state"] != "draft":
        return "superseded", "pending"
    if row["draft_expires_at"] <= now:
        return "expired", "expired"
    return "draft", "pending"


# Command status -> independent stage view (accepted/delivered/applied/quality).
_DELIVERY = {"queued": "pending", "leased": "leased"}


def _delivery(command) -> str:
    """Delivery stage from evidence: a command cancelled/expired while still
    queued (never leased, no report) was not delivered (PR #88 review P2)."""
    if command["status"] in _DELIVERY:
        return _DELIVERY[command["status"]]
    return "delivered" if command["delivered_evidence"] else "not_delivered"
_APPLY = {"received": "received", "applying": "applying",
          "applied_unverified": "applied_unverified", "verified": "verified",
          "failed": "failed", "rejected": "rejected", "expired": "expired",
          "cancelled": "cancelled", "unknown": "unknown"}


def _quality(db, command, plan_payload):
    """Server-side observation check, independent of the device's own claim.

    Conservative by design (PR #88 review P1, #145): only observations that can
    be tied to the applied plan count. The FIRST applied report fixes both the
    set of observed profile revisions (legacy single key and/or #145
    ``observed_profile_revision_ids``, one per sensor_kind) and the time basis.
      * every planned parameter must sit in exactly one of those profiles
        (a profile of this device AND vehicle) with the same sensor_kind and
        unit; otherwise unverifiable,
      * an observation counts when it belongs to the command's vehicle AND
        device, carries the profile that holds that parameter, was captured
        (device clock) at or after the report's reported_at, so late resends of
        data captured before the apply - same or older profile - never count,
        and was received after the command was issued (Server clock: anything
        older cannot belong to it, whatever the device clock said). It may be
        received BEFORE the report: after a time offline the records can be
        uploaded first,
      * ``observed`` needs ONE run in which every planned parameter was seen
        (ECU/GNSS/IMU are separate segments of the same Android run); data from
        different runs is never combined.
    Anything that cannot be tied to the plan is unverifiable, never observed.
    Synthetic observations are reported as such and never as measured data.
    """
    if command["status"] not in ("applied_unverified", "verified"):
        return {"state": "not_applicable"}
    rep = db.execute("""
        SELECT payload, reported_at
        FROM v1_command_reports WHERE command_id=%s
          AND state IN ('applied_unverified','verified')
        ORDER BY received_at, report_id LIMIT 1
    """, (command["command_id"],)).fetchone()
    from .delivery import observed_profiles  # local: delivery imports nothing from here
    names = observed_profiles(rep["payload"]) if rep else []
    if not names:
        return {"state": "unverifiable", "reason": "no_observed_profile"}
    try:
        ids = [UUID(n) for n in names]
    except ValueError:
        return {"state": "unverifiable", "reason": "observed_profile_unknown"}
    profs = db.execute("""
        SELECT profile_revision_id, payload FROM v1_profile_revisions
        WHERE profile_revision_id=ANY(%s) AND device_id=%s AND vehicle_id=%s
    """, (ids, command["device_id"], command["vehicle_id"])).fetchall()
    if len(profs) != len(ids):
        return {"state": "unverifiable", "reason": "observed_profile_unknown"}
    holder, mismatched = {}, []
    for prof in profs:
        kind = prof["payload"].get("sensor_kind", "ecu")
        for item in prof["payload"].get("parameters", []):
            holder.setdefault(item.get("parameter_id"), []).append(
                (prof["profile_revision_id"], kind, item.get("unit")))
    planned = [p["parameter_id"] for p in plan_payload["parameters"]]
    not_in_profile, where = [], {}
    for p in plan_payload["parameters"]:
        found = holder.get(p["parameter_id"], [])
        if not found:
            not_in_profile.append(p["parameter_id"])
        elif len(found) > 1 or found[0][1] != p["sensor_kind"] or found[0][2] != p["unit"]:
            mismatched.append(p["parameter_id"])
        else:
            where[p["parameter_id"]] = found[0][0]
    base = {"observed_profile_revision_id": names[0],
            "observed_profile_revision_ids": sorted(names)}
    if not_in_profile:
        # e.g. a legacy single-revision report for an ECU+GNSS/IMU plan.
        return {"state": "unverifiable", "reason": "observed_profile_lacks_planned_parameters",
                "missing_parameter_ids": not_in_profile, **base}
    if mismatched:
        return {"state": "unverifiable", "reason": "observed_profile_parameter_mismatch",
                "mismatched_parameter_ids": mismatched, **base}
    rows = db.execute("""
        SELECT r.run_id, r.profile_revision_id, v.parameter_id,
               array_agg(DISTINCT r.source_kind) AS kinds
        FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id
        WHERE r.vehicle_id=%s AND r.device_id=%s AND r.kind='observation'
          AND r.profile_revision_id=ANY(%s)
          AND r.received_at>=%s AND r.captured_at>=%s
          AND v.parameter_id = ANY(%s)
        GROUP BY r.run_id, r.profile_revision_id, v.parameter_id
    """, (command["vehicle_id"], command["device_id"], ids,
          command["issued_at"], rep["reported_at"], planned)).fetchall()
    runs = {}
    for r in rows:
        if where.get(r["parameter_id"]) == r["profile_revision_id"]:
            runs.setdefault(r["run_id"], {})[r["parameter_id"]] = set(r["kinds"])
    # Choose the run with the most planned parameters (ties: lowest run_id, stable).
    best = sorted(runs.items(), key=lambda kv: (-len(kv[1]), str(kv[0])))[0] if runs else None
    seen = best[1] if best else {}
    kinds = sorted({k for ks in seen.values() for k in ks})
    missing = [p for p in planned if p not in seen]
    per_sensor = []
    for prof in sorted(profs, key=lambda x: ("ecu", "gnss", "imu").index(
            x["payload"].get("sensor_kind", "ecu"))):
        mine = [p for p in planned if where.get(p) == prof["profile_revision_id"]]
        if not mine:
            continue
        per_sensor.append({
            "sensor_kind": prof["payload"].get("sensor_kind", "ecu"),
            "profile_revision_id": str(prof["profile_revision_id"]),
            "parameter_ids": mine,
            "observed_parameter_ids": [p for p in mine if p in seen],
            "source_kinds": sorted({k for p in mine for k in seen.get(p, ())})})
    return {"state": "observed" if not missing else "awaiting_observations",
            "observed_parameter_ids": sorted(seen), "missing_parameter_ids": missing,
            **base, "run_id": str(best[0]) if best else None, "per_sensor": per_sensor,
            "source_kinds": kinds, "synthetic": "synthetic" in kinds,
            "time_basis": "device_clock_after_applied_report"}


# Prefix of approved_by/decided_by for a change accepted by technical validation alone.
# The rest is the authenticated requester; no human reviewed or confirmed the plan.
DIRECT_ACTOR = "direct:"


def approval_basis(approved) -> str | None:
    if not approved:
        return None
    return "direct_request" if approved["decided_by"].startswith(DIRECT_ACTOR) else "manual"


def outcome(commands, measuring=True) -> str | None:
    """One-word result of the newest delivery. ``state`` only says whether the plan may
    still be delivered (it becomes ``expired`` even after a successful application)."""
    if not commands:
        return None
    last = commands[-1]
    if last["status"] in ("applied_unverified", "verified"):
        q = last["stages"]["quality"]
        if q["state"] == "observed":
            return "observed_synthetic" if q.get("synthetic") else "observed"
        return "applied_not_observed"
    if last["status"] == "queued" and not measuring:
        return "waiting_for_recording"
    return {"queued": "waiting_for_device", "leased": "fetched_by_device",
            "received": "applying"}.get(last["status"], last["status"])


def get_plan_status(principal: Principal, vehicle_id, plan_revision_id) -> dict:
    vid = _require(principal, "reader", vehicle_id)
    pid = _uuid(plan_revision_id, "plan_revision_id")
    with _connect() as db:
        row = load_plan(db, pid, vid)
        decided = decisions(db, pid)
        state, approval_state = plan_state(row, decided)
        approved = decided.get("approved")
        cmds = db.execute("""
            SELECT c.command_id, c.device_id, c.vehicle_id, c.issued_at,
                   CASE WHEN c.status='queued' AND c.lease_until IS NULL
                             AND c.expires_at<=now()
                        THEN 'expired' ELSE c.status END AS status,
                   c.expires_at, c.updated_at,
                   (c.lease_until IS NOT NULL OR EXISTS (
                      SELECT 1 FROM v1_command_reports cr WHERE cr.command_id=c.command_id
                   )) AS delivered_evidence,
                   (SELECT cr.payload->>'result_reason' FROM v1_command_reports cr
                    WHERE cr.command_id=c.command_id AND cr.state=c.status
                      AND c.status IN ('failed','rejected')
                    ORDER BY cr.received_at DESC, cr.report_id LIMIT 1) AS result_reason,
                   rs.resolved_status, rs.resolved_at, rs.previous_status
            FROM v1_command_requests c
            LEFT JOIN v1_command_resolutions rs ON rs.command_id=c.command_id
            WHERE plan_revision_id=%s
              AND action='apply_measurement_plan'
            ORDER BY issued_at, command_id
        """, (pid,)).fetchall()
        measuring = not cmds or cmds[-1]["status"] != "queued" or measuring_ecu(
            db, vid, cmds[-1]["device_id"])
        commands = []
        for c in cmds:
            extra = {}
            if c["resolved_status"]:
                # M3 #144: operator closed an unknown command; the reason text
                # stays in the management audit and is not returned here.
                extra["resolution"] = {"by": "operator",
                                       "previous_status": c["previous_status"],
                                       "resolved_status": c["resolved_status"],
                                       "resolved_at": c["resolved_at"].isoformat()}
            if c["result_reason"]:
                extra["result_reason"] = c["result_reason"]   # the device's own words
            commands.append({
                "command_id": str(c["command_id"]), "device_id": str(c["device_id"]),
                "status": c["status"], "updated_at": c["updated_at"].isoformat(),
                "expires_at": c["expires_at"].isoformat(),
                "stages": {
                    "accepted": "approved" if approved else "pending",
                    "delivery": _delivery(c),
                    "application": _APPLY.get(c["status"], "not_started"),
                    "quality": _quality(db, c, row["plan_payload"]),
                },
                **extra,
            })
    return {
        "plan_revision_id": str(pid), "task_id": str(row["task_id"]),
        "revision_number": row["revision_number"], "state": state,
        "content_hash": row["content_hash"],
        "validation": row["validation"],
        "draft_expires_at": row["draft_expires_at"].isoformat(),
        "approval": {
            "state": approval_state,
            "approval_scope_id": (str(approved["approval_scope_id"]) if approved else None),
            "expires_at": (approved["expires_at"].isoformat() if approved else None),
            "basis": approval_basis(approved),
        },
        "outcome": outcome(commands, measuring),
        "parameters": row["plan_payload"]["parameters"],
        "commands": commands,
    }
