"""Read-side review data for measurement plans on management surfaces (W4-A, #128).

Used by the management API (``product_v1.admin_api.routers.plans``). Like
``approval``, this module is NOT exported to the product MCP. It adds only what a
human reviewer needs on top of ``approval.show_plan``: a plan list across the
caller's vehicles, the decision history, the base revision for a before/after
view, and the mock-delivery situation. All state is derived with the canonical
``service.plan_state``; nothing here changes data.

Actor identities are never returned in full: only their origin (``mcp`` /
``web_admin`` / ``cli`` / ``other``) and a 12-hex non-reversible hint.
"""
import hashlib

from .. import server_settings
from ..principal import Principal
from . import approval, delivery
from .errors import PlanError
from .service import DIRECT_ACTOR, _connect, _uuid, plan_state

STATES = ("draft", "approved", "rejected", "revoked", "expired", "superseded")
STATE_ALIASES = {"pending": "draft"}   # "pending approval" == a current draft
LIST_MAX = 100
SCAN_MAX = 1000                        # rows examined per list call (newest first)


def actor(subject: str | None) -> dict | None:
    """Origin + short hash of a stored actor string (created_by / decided_by)."""
    if not subject:
        return None
    if subject.startswith(DIRECT_ACTOR):
        # M3.1: accepted by technical validation on this requester's behalf, not reviewed.
        return {**actor(subject[len(DIRECT_ACTOR):]), "automatic": True}
    if subject.startswith(("web:", "access:")):
        origin = "web_admin"           # "web:<user_id>" (W6 assertion); "access:" = pre-W6 rows
    elif subject.startswith("cli:"):
        origin = "cli"
    elif "|" in subject:
        origin = "mcp"                 # product MCP subjects are "<issuer>|<sub>"
    else:
        origin = "other"
    return {"origin": origin, "hint": hashlib.sha256(subject.encode()).hexdigest()[:12]}


def _reader(principal):
    if not isinstance(principal, Principal) or not (
            principal.has_role("approver") or principal.has_role("reader")):
        raise PlanError("forbidden", "Role not permitted")


def available_actions(state: str, validation_ok: bool, approved: bool) -> list[str]:
    """Which approval.* calls can currently succeed (UI hint only).

    Mirrors the preconditions of approve_plan / reject_plan / revoke_approval /
    issue_apply_command, which re-check everything under a row lock; this list only
    keeps the UI from offering buttons that are certain to fail.
    """
    actions = []
    if state == "draft" and validation_ok:
        actions.append("approve")
    if state in ("draft", "expired") and not approved:
        actions.append("reject")
    if state == "approved":
        actions.append("issue")
    if approved and state != "revoked":
        actions.append("revoke")
    return actions


def _decisions_by_plan(db, plan_ids):
    out = {}
    if not plan_ids:
        return out
    for r in db.execute("""
        SELECT d.plan_revision_id, d.decision, d.approval_scope_id, d.decided_at,
               d.content_hash, a.starts_at, a.expires_at, a.revoked_at
        FROM v1_plan_decisions d
        LEFT JOIN v1_approval_scopes a ON a.approval_scope_id=d.approval_scope_id
        WHERE d.plan_revision_id = ANY(%s) ORDER BY d.decided_at, d.decision_id
    """, (list(plan_ids),)).fetchall():
        out.setdefault(r["plan_revision_id"], {})[r["decision"]] = r
    return out


def list_plans(principal: Principal, vehicle_id=None, state=None, limit: int = 50) -> dict:
    """Newest-first plans of the caller's vehicles, filtered by derived state."""
    _reader(principal)
    if state is not None:
        state = STATE_ALIASES.get(state, state)
        if state not in STATES:
            raise PlanError("invalid_argument", "Unknown plan state",
                            {"field": "state", "allowed": list(STATES) + list(STATE_ALIASES)})
    if type(limit) is not int or not 1 <= limit <= LIST_MAX:
        raise PlanError("invalid_argument", "limit out of range",
                        {"field": "limit", "min": 1, "max": LIST_MAX})
    if vehicle_id is not None:
        vid = _uuid(vehicle_id, "vehicle_id")
        if not principal.may_access(vid):
            raise PlanError("not_found", "Vehicle not found")
        vehicles = [vid]
    else:
        vehicles = sorted(principal.vehicle_ids, key=str)
    if not vehicles:
        return {"plans": [], "truncated": False}
    with _connect() as db:
        rows = db.execute("""
            SELECT m.plan_revision_id, m.task_id, m.vehicle_id, m.base_plan_revision_id,
                   m.created_by, m.purpose, m.content_hash, m.validation_ok,
                   m.draft_expires_at, m.created_at, p.revision_number,
                   jsonb_array_length(p.plan_payload->'parameters') AS parameter_count,
                   t.state AS task_state, v.display_name AS vehicle_display_name,
                   (SELECT max(revision_number) FROM v1_plan_revisions x
                    WHERE x.task_id=m.task_id) AS latest_revision
            FROM v1_measurement_plans m
            JOIN v1_plan_revisions p ON p.plan_revision_id=m.plan_revision_id
            JOIN v1_tasks t ON t.task_id=m.task_id
            JOIN v1_vehicles v ON v.vehicle_id=m.vehicle_id
            WHERE m.vehicle_id = ANY(%s)
            ORDER BY m.created_at DESC, m.plan_revision_id
            LIMIT %s
        """, (vehicles, SCAN_MAX + 1)).fetchall()
        scan_truncated = len(rows) > SCAN_MAX
        rows = rows[:SCAN_MAX]
        decided = _decisions_by_plan(db, [r["plan_revision_id"] for r in rows])
    plans = []
    for r in rows:
        d = decided.get(r["plan_revision_id"], {})
        st, approval_state = plan_state(r, d)
        if state is not None and st != state:
            continue
        if len(plans) == limit:
            return {"plans": plans, "truncated": True}
        approved = d.get("approved")
        plans.append({
            "plan_revision_id": str(r["plan_revision_id"]), "task_id": str(r["task_id"]),
            "vehicle_id": str(r["vehicle_id"]),
            "vehicle_display_name": r["vehicle_display_name"],
            "revision_number": r["revision_number"], "state": st,
            "approval_state": approval_state, "purpose": r["purpose"],
            "parameter_count": r["parameter_count"], "validation_ok": r["validation_ok"],
            "content_hash": r["content_hash"],
            "base_plan_revision_id": (str(r["base_plan_revision_id"])
                                      if r["base_plan_revision_id"] else None),
            "created_by": actor(r["created_by"]),
            "created_at": r["created_at"].isoformat(),
            "draft_expires_at": r["draft_expires_at"].isoformat(),
            "approval_expires_at": approved["expires_at"].isoformat() if approved else None,
            "available_actions": available_actions(st, r["validation_ok"], approved is not None),
        })
    return {"plans": plans, "truncated": scan_truncated}


def plan_detail(principal: Principal, plan_revision_id) -> dict:
    """``approval.show_plan`` plus history, base revision and mock-delivery facts."""
    status = approval.show_plan(principal, plan_revision_id)   # approver role, scope checks
    pid = _uuid(plan_revision_id, "plan_revision_id")
    with _connect() as db:
        meta = db.execute("""
            SELECT m.created_by, m.created_at, m.purpose, m.base_plan_revision_id,
                   m.capability_snapshot_id, m.validation_ok, v.display_name
            FROM v1_measurement_plans m JOIN v1_vehicles v ON v.vehicle_id=m.vehicle_id
            WHERE m.plan_revision_id=%s
        """, (pid,)).fetchone()
        history = [{
            "decision": r["decision"], "decided_at": r["decided_at"].isoformat(),
            "decided_by": actor(r["decided_by"]), "reason": r["reason"],
            "approval_expires_at": r["expires_at"].isoformat() if r["expires_at"] else None,
        } for r in db.execute("""
            SELECT d.decision, d.decided_at, d.decided_by, d.reason, a.expires_at
            FROM v1_plan_decisions d
            LEFT JOIN v1_approval_scopes a ON a.approval_scope_id=d.approval_scope_id
            WHERE d.plan_revision_id=%s ORDER BY d.decided_at, d.decision_id
        """, (pid,)).fetchall()]
        revisions = [{"plan_revision_id": str(r["plan_revision_id"]),
                      "revision_number": r["revision_number"],
                      "created_at": r["created_at"].isoformat()}
                     for r in db.execute("""
            SELECT plan_revision_id, revision_number, created_at FROM v1_plan_revisions
            WHERE task_id=%s ORDER BY revision_number
        """, (status["task_id"],)).fetchall()]
        # The stored (hashed) plan has no availability: show what it was validated against.
        readable = {r["parameter_id"]: r["availability"] for r in db.execute("""
            SELECT parameter_id, availability FROM v1_capability_parameters
            WHERE snapshot_id=%s
        """, (meta["capability_snapshot_id"],)).fetchall()}
        base = None
        if meta["base_plan_revision_id"]:
            b = db.execute("""SELECT plan_payload FROM v1_plan_revisions
                WHERE plan_revision_id=%s""", (meta["base_plan_revision_id"],)).fetchone()
            base = {"plan_revision_id": str(meta["base_plan_revision_id"]),
                    "parameters": b["plan_payload"]["parameters"] if b else None}
        devices = [{"device_id": str(r["device_id"]), "plan_delivery_mode": "simulated"}
                   for r in db.execute("""
            SELECT device_id FROM v1_devices WHERE vehicle_id=%s AND revoked_at IS NULL
              AND plan_delivery_mode='simulated' ORDER BY device_id
        """, (status["vehicle_id"],)).fetchall()]
    parameters = []
    for item in status["parameters"]:
        # GNSS/IMU come from the fixed catalog, never from a device report (service._catalog).
        availability = (readable.get(item["parameter_id"], "unknown")
                        if item["sensor_kind"] == "ecu" else "defined")
        parameters.append({**item, "availability": availability,
                           "verified": availability == "verified_readable"})
    status.update({
        "parameters": parameters,
        "vehicle_display_name": meta["display_name"], "purpose": meta["purpose"],
        "created_by": actor(meta["created_by"]), "created_at": meta["created_at"].isoformat(),
        "capability_snapshot_id": (str(meta["capability_snapshot_id"])
                                   if meta["capability_snapshot_id"] else None),
        "base": base, "task_revisions": revisions, "history": history,
        "available_actions": available_actions(
            status["state"], meta["validation_ok"],
            status["approval"]["approval_scope_id"] is not None),
        "delivery": {
            # Facts only. "simulated" is a historical name for "delivery permitted" (#151).
            "simulated_devices": devices,
            "command_claim_enabled": server_settings.claim_enabled(),
            "simulated_delivery_enabled": server_settings.plan_flag(),
        },
    })
    return status


__all__ = ["list_plans", "plan_detail", "available_actions", "actor", "STATES"]
