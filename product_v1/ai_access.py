"""Who may use the vehicle data through an AI application (MCP), for the management API.

Works on the same grant tables as the CLI ``python -m product_mcp.admin`` (0007_mcp_authz) and
writes the same ``v1_mcp_grant_audit``. Only the roles that MCP acts with (reader, planner) can
be given here; other roles in the table are left alone.

A person is a ``subject``: ``romlogger|<Web user id>`` for the accounts of this server
(product_mcp provider ``local``), or ``<issuer>|<sub>`` of an external identity provider.
"""
from __future__ import annotations

from uuid import UUID

from psycopg.types.json import Jsonb

from . import store

LOCAL_ISSUER = "romlogger"
ROLES = ("reader", "planner")


class AccessError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _subject(value) -> str:
    if (not isinstance(value, str) or not 3 <= len(value) <= 512 or value != value.strip()
            or any(ord(c) < 32 for c in value)):
        raise AccessError("invalid_subject", "subject must be '<issuer>|<sub>'")
    issuer, sep, sub = value.partition("|")
    if not issuer or not sep or not sub:
        raise AccessError("invalid_subject", "subject must be '<issuer>|<sub>'")
    return value


def list_access() -> list[dict]:
    with store.connect() as db:
        rows = db.execute("""
            SELECT s.subject, s.label, s.created_at, s.disabled_at,
              ARRAY(SELECT role FROM v1_mcp_role_grants g WHERE g.subject=s.subject ORDER BY role) AS roles,
              ARRAY(SELECT vehicle_id::text FROM v1_mcp_vehicle_grants g JOIN v1_vehicles v USING (vehicle_id)
                    WHERE g.subject=s.subject AND v.removed_at IS NULL ORDER BY 1) AS vehicle_ids
            FROM v1_mcp_subjects s ORDER BY s.created_at, s.subject""").fetchall()
    return [{"subject": r["subject"], "label": r["label"], "disabled": r["disabled_at"] is not None,
             "roles": r["roles"], "vehicle_ids": r["vehicle_ids"]} for r in rows]


def set_access(actor: str, subject, roles, vehicle_ids, label=None) -> None:
    """Make the subject's reader/planner roles and vehicles exactly these. None left = no access."""
    subject = _subject(subject)
    want_roles, want_vehicles = set(roles), {UUID(str(v)) for v in vehicle_ids}
    if want_roles - set(ROLES):
        raise AccessError("invalid_role", "role must be reader or planner")
    if "planner" in want_roles and "reader" not in want_roles:
        raise AccessError("invalid_role", "planner needs reader")
    if label is not None and (not isinstance(label, str) or not 1 <= len(label.strip()) <= 200):
        raise AccessError("invalid_label", "label must be 1-200 characters")
    with store.connect() as db:
        def audit(action, detail):
            db.execute("INSERT INTO v1_mcp_grant_audit(actor, action, subject, detail) VALUES (%s,%s,%s,%s)",
                       (actor, action, subject, Jsonb(detail)))

        if db.execute("INSERT INTO v1_mcp_subjects(subject, label) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                      (subject, label and label.strip())).rowcount:
            audit("add_subject", {})
        # Serialises concurrent edits of one person.
        row = db.execute("SELECT disabled_at FROM v1_mcp_subjects WHERE subject=%s FOR UPDATE", (subject,)).fetchone()
        if label is not None:
            db.execute("UPDATE v1_mcp_subjects SET label=%s WHERE subject=%s", (label.strip(), subject))
        if row["disabled_at"] is not None and want_roles:
            db.execute("UPDATE v1_mcp_subjects SET disabled_at=NULL WHERE subject=%s", (subject,))
            audit("enable_subject", {})
        known = {r["vehicle_id"] for r in db.execute(
            "SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id = ANY(%s) AND removed_at IS NULL", (list(want_vehicles),))}
        if known != want_vehicles:
            raise AccessError("unknown_vehicle", "unknown vehicle")
        have_roles = {r["role"] for r in db.execute(
            "SELECT role FROM v1_mcp_role_grants WHERE subject=%s", (subject,))} & set(ROLES)
        # A removed vehicle is not on the screen: its grant is kept for when it is restored.
        have_vehicles = {r["vehicle_id"] for r in db.execute(
            "SELECT vehicle_id FROM v1_mcp_vehicle_grants g JOIN v1_vehicles v USING (vehicle_id)"
            " WHERE g.subject=%s AND v.removed_at IS NULL", (subject,))}
        for role in sorted(want_roles - have_roles):
            db.execute("INSERT INTO v1_mcp_role_grants(subject, role) VALUES (%s,%s)", (subject, role))
            audit("grant_role", {"role": role})
        for role in sorted(have_roles - want_roles):
            db.execute("DELETE FROM v1_mcp_role_grants WHERE subject=%s AND role=%s", (subject, role))
            audit("revoke_role", {"role": role})
        for vid in sorted(want_vehicles - have_vehicles):
            db.execute("INSERT INTO v1_mcp_vehicle_grants(subject, vehicle_id) VALUES (%s,%s)", (subject, vid))
            audit("grant_vehicle", {"vehicle_id": str(vid)})
        for vid in sorted(have_vehicles - want_vehicles):
            db.execute("DELETE FROM v1_mcp_vehicle_grants WHERE subject=%s AND vehicle_id=%s", (subject, vid))
            audit("revoke_vehicle", {"vehicle_id": str(vid)})
