"""Which Web Console user may do what with which vehicle (#192).

Contract: docs/interfaces/vehicle_access_v1.md. Owners are not listed here: they may do
everything with every vehicle, and the Web Console knows who they are. Everybody else has one
row per vehicle in ``v1_vehicle_access``; no row, or one that has expired, means no access.

ROLE_ALLOWS is the only place that says what a role may do on this side. The Web Console
(romlogger_web/vehicle_access.py) decides what is shown.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID

from . import store
from .principal import Principal

ROLE_ALLOWS = {
    # What the services know as reader / planner / approver / admin (principal.ROLES).
    "viewer": frozenset({"reader"}),
    "manager": frozenset({"reader", "planner", "approver", "admin"}),
}
USER_ID = re.compile(r"^[0-9A-Za-z-]{1,64}$")
# Rows that count now. A removed vehicle keeps its rows for when it is restored.
_ACTIVE = ("(expires_at IS NULL OR expires_at > now()) AND vehicle_id IN "
           "(SELECT vehicle_id FROM v1_vehicles WHERE removed_at IS NULL)")


class AccessError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def managed_vehicles(db, user_id: str) -> frozenset[UUID]:
    return frozenset(r["vehicle_id"] for r in db.execute(
        f"SELECT vehicle_id FROM v1_vehicle_access WHERE user_id=%s AND role='manager' AND {_ACTIVE}",
        (user_id,)))


def ai_principal(db, subject: str, user_id: str) -> Principal:
    """The caller of an AI application: only the vehicles whose row allows AI."""
    rows = db.execute(
        f"SELECT vehicle_id, role, show_position FROM v1_vehicle_access "
        f"WHERE user_id=%s AND allow_ai AND {_ACTIVE}", (user_id,)).fetchall()
    ai_roles = frozenset({"reader", "planner"})          # never approver/admin through an AI
    roles = {r["vehicle_id"]: ROLE_ALLOWS[r["role"]] & ai_roles for r in rows}
    return Principal(
        subject=subject, roles=frozenset().union(*roles.values()), vehicle_ids=frozenset(roles),
        vehicle_roles=roles,
        position_hidden=frozenset(r["vehicle_id"] for r in rows
                                  if r["role"] != "manager" and not r["show_position"]))


def _user_id(value) -> str:
    if not isinstance(value, str) or not USER_ID.fullmatch(value):
        raise AccessError("invalid_request", "user_id is invalid")
    return value


def _current_role(db, user_id: str, vehicle_id: UUID) -> str | None:
    # Serialises changes of one vehicle, so a manager cannot race an owner's change.
    db.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE", (vehicle_id,))
    row = db.execute("SELECT role FROM v1_vehicle_access WHERE user_id=%s AND vehicle_id=%s",
                     (user_id, vehicle_id)).fetchone()
    return row and row["role"]


def _may_change(owner: bool, *roles: str | None) -> None:
    """A manager shares with viewers only; managers are the owner's decision."""
    if not owner and "manager" in roles:
        raise AccessError("forbidden", "only an owner may change a manager")


def set_access(db, vehicle_id: UUID, user_id, role: str, show_position: bool, allow_ai: bool,
               expires_at: datetime | None, *, by_owner: bool) -> None:
    user_id = _user_id(user_id)
    if role not in ROLE_ALLOWS:
        raise AccessError("invalid_request", "role must be viewer or manager")
    if expires_at is not None and (expires_at.tzinfo is None or expires_at <= datetime.now(timezone.utc)):
        raise AccessError("expiry_in_past", "expires_at must be in the future")
    _may_change(by_owner, role, _current_role(db, user_id, vehicle_id))
    db.execute("""
        INSERT INTO v1_vehicle_access(user_id, vehicle_id, role, show_position, allow_ai, expires_at)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (user_id, vehicle_id) DO UPDATE SET role=EXCLUDED.role,
          show_position=EXCLUDED.show_position, allow_ai=EXCLUDED.allow_ai,
          expires_at=EXCLUDED.expires_at, updated_at=now()""",
               (user_id, vehicle_id, role, show_position or role == "manager", allow_ai, expires_at))


def remove_access(db, vehicle_id: UUID, user_id, *, by_owner: bool) -> bool:
    user_id = _user_id(user_id)
    _may_change(by_owner, _current_role(db, user_id, vehicle_id))
    return db.execute("DELETE FROM v1_vehicle_access WHERE user_id=%s AND vehicle_id=%s",
                      (user_id, vehicle_id)).rowcount > 0
