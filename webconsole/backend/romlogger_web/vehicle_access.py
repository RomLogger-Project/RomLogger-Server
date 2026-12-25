"""What a logged-in user may see (docs/interfaces/vehicle_access_v1.md).

An owner sees every vehicle. Everybody else sees the vehicles with a current row in
``v1_vehicle_access``; the row also says whether the position is shown. The rows are read
on every request, so a change or an expiry takes effect at once. What a manager may change
is decided by the management API, which reads the same table.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from .auth.principal import WebPrincipal
from .db import DataError

_ACTIVE = "(expires_at IS NULL OR expires_at > now())"


@dataclass(frozen=True)
class Access:
    role: str                 # "owner" | "manager" | "viewer"
    position: bool            # latitude/longitude may be shown

    @property
    def manage(self) -> bool:
        return self.role != "viewer"

    def view(self) -> dict:
        return {"role": self.role, "show_position": self.position}


OWNER = Access("owner", True)


def _access(row) -> Access:
    return Access(row["role"], row["role"] == "manager" or row["show_position"])


def for_vehicle(conn, principal: WebPrincipal, vid: UUID) -> Access | None:
    if principal.role == "owner":
        return OWNER
    row = conn.execute(f"SELECT role, show_position FROM v1_vehicle_access "
                       f"WHERE user_id=%s AND vehicle_id=%s AND {_ACTIVE}", (principal.user_id, vid)).fetchone()
    return _access(row) if row else None


def all_vehicles(conn, principal: WebPrincipal) -> dict[UUID, Access] | None:
    """Access per vehicle; None = every vehicle (owner)."""
    if principal.role == "owner":
        return None
    return {r["vehicle_id"]: _access(r) for r in conn.execute(
        f"SELECT vehicle_id, role, show_position FROM v1_vehicle_access WHERE user_id=%s AND {_ACTIVE}",
        (principal.user_id,))}


def require_position(access: Access) -> None:
    if not access.position:
        raise DataError(403, "position_not_shared", "この車両の位置情報は共有されていません")


def shares(conn, vid: UUID) -> list[dict]:
    return conn.execute(
        f"""SELECT a.user_id, a.role, a.show_position, a.allow_ai, a.expires_at, NOT {_ACTIVE} AS expired,
              (SELECT count(*) FROM v1_devices d WHERE d.vehicle_id=a.vehicle_id
                 AND d.registered_by=a.user_id AND d.revoked_at IS NULL) AS active_devices
            FROM v1_vehicle_access a WHERE a.vehicle_id=%s ORDER BY a.created_at, a.user_id""",
        (vid,)).fetchall()
