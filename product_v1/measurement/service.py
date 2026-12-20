"""Measurement plan service: plannable parameters, immutable drafts, status.

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §4 and
docs/interfaces/measurement_plan_v1.md. psycopg only (no MCP/FastAPI imports).

These three functions are the ONLY ones the product MCP may call. They never
approve, never issue a command and never contact a device. A draft created by
an AI/MCP planner stays a draft until a human approves it through the
management CLI (``product_v1.measurement.approval``).
"""
from datetime import datetime, timedelta, timezone
from math import isfinite
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .. import sensors, store
from ..principal import Principal
from .errors import PlanError

PAYLOAD_SCHEMA = "romlogger.measurement_plan.v1"

# Server-side planning limits (v0.1). The ECU limit mirrors the Agent's
# K-Line guard (profile.maxParams=20); the Agent still enforces its own guard.
LIMITS = {
    "max_parameters": 20,          # ECU (K-Line) parameters per plan
    "max_rate_hz": 10.0,           # highest per-parameter rate accepted for ECU
    "max_total_parameters": 50,    # all sensor kinds together
    "per_sensor": {
        "ecu": {"max_parameters": 20, "max_rate_hz": 10.0},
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


def _latest_snapshot(db, vid):
    return db.execute("""
        SELECT snapshot_id, observed_at FROM v1_capability_snapshots
        WHERE vehicle_id=%s ORDER BY observed_at DESC, created_at DESC, snapshot_id
        LIMIT 1
    """, (vid,)).fetchone()


def _catalog(db, vid):
    """Return (snapshot_id|None, {parameter_id: entry})."""
    snap = _latest_snapshot(db, vid)
    entries = {}
    if snap:
        for row in db.execute("""
            SELECT parameter_id,name,unit,availability FROM v1_capability_parameters
            WHERE snapshot_id=%s ORDER BY parameter_id
        """, (snap["snapshot_id"],)).fetchall():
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
    return (snap["snapshot_id"] if snap else None), entries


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
        ok = not any(p["severity"] == "error" for p in problems)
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
            "purpose": text,
            "parameters": [{k: p[k] for k in ("parameter_id", "name", "unit",
                                              "sensor_kind", "rate_hz")}
                           for p in resolved],
        }
        content_hash = store.digest(payload)
        validation = {"ok": ok, "problems": problems}
        db.execute("""INSERT INTO v1_plan_revisions
            (plan_revision_id,task_id,revision_number,plan_payload) VALUES (%s,%s,%s,%s)""",
                   (plan_id, task_id, revision_number, Jsonb(payload)))
        db.execute("""INSERT INTO v1_measurement_plans
            (plan_revision_id,task_id,vehicle_id,base_plan_revision_id,capability_snapshot_id,
             created_by,purpose,content_hash,validation,validation_ok,draft_expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()+make_interval(secs=>%s))""",
                   (plan_id, task_id, vid, base, snapshot_id, principal.subject[:256], text,
                    content_hash, Jsonb(validation), ok, expires_in_seconds))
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
        SELECT d.decision, d.approval_scope_id, d.decided_at, d.content_hash,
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

    Conservative by design (PR #88 review P1): only observations that can be
    tied to the applied plan count. An observation counts when it
      * belongs to the command's vehicle AND device,
      * carries the observed_profile_revision_id named in the applied report
        (a profile of this device/vehicle that contains every planned parameter),
      * was received by the Server after that report, and
      * was captured (device clock) at or after the report's reported_at, so a
        late resend of data captured before the apply - same or older profile -
        never counts. Both timestamps come from the same device clock; data
        captured between apply and report is ignored (stays awaiting).
    Anything that cannot be tied to the plan is unverifiable, never observed.
    Synthetic observations are reported as such and never as measured data.
    """
    if command["status"] not in ("applied_unverified", "verified"):
        return {"state": "not_applicable"}
    rep = db.execute("""
        SELECT payload->>'observed_profile_revision_id' AS profile, received_at, reported_at
        FROM v1_command_reports WHERE command_id=%s
          AND state IN ('applied_unverified','verified')
        ORDER BY received_at LIMIT 1
    """, (command["command_id"],)).fetchone()
    if not rep or not rep["profile"]:
        return {"state": "unverifiable", "reason": "no_observed_profile"}
    try:
        profile_id = UUID(rep["profile"])
    except ValueError:
        return {"state": "unverifiable", "reason": "observed_profile_unknown"}
    prof = db.execute("""
        SELECT payload FROM v1_profile_revisions
        WHERE profile_revision_id=%s AND device_id=%s AND vehicle_id=%s
    """, (profile_id, command["device_id"], command["vehicle_id"])).fetchone()
    if not prof:
        return {"state": "unverifiable", "reason": "observed_profile_unknown"}
    planned = [p["parameter_id"] for p in plan_payload["parameters"]]
    in_profile = {p.get("parameter_id") for p in prof["payload"].get("parameters", [])}
    not_in_profile = [p for p in planned if p not in in_profile]
    if not_in_profile:
        # e.g. GNSS/IMU items that live in another (child) profile: the current
        # contract cannot tie them to this report, so do not claim success.
        return {"state": "unverifiable", "reason": "observed_profile_lacks_planned_parameters",
                "missing_parameter_ids": not_in_profile}
    rows = db.execute("""
        SELECT v.parameter_id, array_agg(DISTINCT r.source_kind) AS kinds
        FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id
        WHERE r.vehicle_id=%s AND r.device_id=%s AND r.kind='observation'
          AND r.profile_revision_id=%s
          AND r.received_at>=%s AND r.captured_at>=%s
          AND v.parameter_id = ANY(%s)
        GROUP BY v.parameter_id
    """, (command["vehicle_id"], command["device_id"], profile_id,
          rep["received_at"], rep["reported_at"], planned)).fetchall()
    seen = {r["parameter_id"] for r in rows}
    kinds = sorted({k for r in rows for k in r["kinds"]})
    missing = [p for p in planned if p not in seen]
    return {"state": "observed" if not missing else "awaiting_observations",
            "observed_parameter_ids": sorted(seen), "missing_parameter_ids": missing,
            "observed_profile_revision_id": str(profile_id),
            "source_kinds": kinds, "synthetic": "synthetic" in kinds,
            "time_basis": "device_clock_after_applied_report"}


def get_plan_status(principal: Principal, vehicle_id, plan_revision_id) -> dict:
    vid = _require(principal, "reader", vehicle_id)
    pid = _uuid(plan_revision_id, "plan_revision_id")
    with _connect() as db:
        row = load_plan(db, pid, vid)
        decided = decisions(db, pid)
        state, approval_state = plan_state(row, decided)
        approved = decided.get("approved")
        cmds = db.execute("""
            SELECT c.command_id, c.device_id, c.vehicle_id, c.status, c.issued_at,
                   c.expires_at, c.updated_at,
                   (c.lease_until IS NOT NULL OR EXISTS (
                      SELECT 1 FROM v1_command_reports cr WHERE cr.command_id=c.command_id
                   )) AS delivered_evidence
            FROM v1_command_requests c WHERE plan_revision_id=%s
              AND action='apply_measurement_plan'
            ORDER BY issued_at, command_id
        """, (pid,)).fetchall()
        commands = []
        for c in cmds:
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
        },
        "parameters": row["plan_payload"]["parameters"],
        "commands": commands,
    }
