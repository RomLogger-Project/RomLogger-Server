"""Vehicle and device inventory for the management API (W3, #129).

Transport independent: the admin API routers and tests call these functions; no
FastAPI imports. Enrollment (pairing codes) stays in ``enrollment`` and device
revocation in ``credentials``; this module lists, creates, renames, removes and restores.
Removing hides a vehicle and disables its devices; no recorded data is deleted.

Never returns or reads ``v1_devices.token_sha256`` or ``v1_enrollment_codes.code_hmac``
(the management DB role cannot read them either). Missing values are ``None``, never 0
or an estimate.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime
from uuid import UUID, uuid4

from . import store, vehicle_access

MAX_NAME = 80
DEVICE_STATES = ("active", "revoked", "all")


class InventoryError(ValueError):
    """Value-free error: ``code`` is one of invalid_request / not_found."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def normalize_display_name(value) -> str:
    if not isinstance(value, str):
        raise InventoryError("invalid_request", "display_name must be a string")
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise InventoryError("invalid_request", f"display_name must be 1-{MAX_NAME} characters")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn") for c in name):
        raise InventoryError("invalid_request", "display_name contains control characters")
    return name


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


_VEHICLE_SQL = """
    SELECT v.vehicle_id, v.display_name, v.created_at,
      (SELECT count(*) FROM v1_devices d
        WHERE d.vehicle_id=v.vehicle_id AND d.revoked_at IS NULL) AS active_devices,
      (SELECT count(*) FROM v1_devices d
        WHERE d.vehicle_id=v.vehicle_id AND d.revoked_at IS NOT NULL) AS revoked_devices,
      (SELECT r.received_at FROM v1_records r WHERE r.vehicle_id=v.vehicle_id
        ORDER BY r.ingest_seq DESC LIMIT 1) AS last_received_at,
      pc.enrollment_id AS pending_enrollment_id, pc.expires_at AS pending_expires_at
    FROM v1_vehicles v
    LEFT JOIN LATERAL (
      SELECT c.enrollment_id, c.expires_at FROM v1_enrollment_codes c
      WHERE c.vehicle_id=v.vehicle_id AND c.consumed_at IS NULL AND c.revoked_at IS NULL
        AND c.expires_at > now()
      ORDER BY c.created_at DESC LIMIT 1) pc ON true
"""


def _vehicle(row) -> dict:
    pending = None
    if row["pending_enrollment_id"]:
        pending = {"enrollment_id": str(row["pending_enrollment_id"]),
                   "expires_at": _iso(row["pending_expires_at"])}
    return {
        "vehicle_id": str(row["vehicle_id"]),
        "display_name": row["display_name"],
        "created_at": _iso(row["created_at"]),
        "devices": {"active": row["active_devices"], "revoked": row["revoked_devices"]},
        "last_received_at": _iso(row["last_received_at"]),
        "pending_code": pending,
    }


def list_vehicles(vehicle_ids: frozenset[UUID]) -> list[dict]:
    """Vehicles among ``vehicle_ids`` (the caller's scope; empty == none)."""
    if not vehicle_ids:
        return []
    with store.connect() as db:
        rows = db.execute(_VEHICLE_SQL + " WHERE v.vehicle_id = ANY(%s)"
                          " ORDER BY v.display_name, v.vehicle_id",
                          (list(vehicle_ids),)).fetchall()
    return [_vehicle(r) for r in rows]


def get_vehicle(vehicle_id: UUID, db=None) -> dict:
    if db is None:
        with store.connect() as conn:
            return get_vehicle(vehicle_id, conn)
    row = db.execute(_VEHICLE_SQL + " WHERE v.vehicle_id=%s", (vehicle_id,)).fetchone()
    if not row:
        raise InventoryError("not_found", "Unknown vehicle")
    return _vehicle(row)


def create_vehicle(display_name, manager_user_id: str | None = None) -> dict:
    """``manager_user_id``: a user who is not an owner becomes the manager of what they add."""
    name = normalize_display_name(display_name)
    vehicle_id = uuid4()  # never chosen by the client
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle_id, name))
        if manager_user_id is not None:
            vehicle_access.set_access(db, vehicle_id, manager_user_id, "manager", True, True, None, by_owner=True)
        return get_vehicle(vehicle_id, db)


def rename_vehicle(vehicle_id: UUID, display_name) -> dict:
    name = normalize_display_name(display_name)
    with store.connect() as db:
        done = db.execute("UPDATE v1_vehicles SET display_name=%s WHERE vehicle_id=%s"
                          " RETURNING vehicle_id", (name, vehicle_id)).fetchone()
        if not done:
            raise InventoryError("not_found", "Unknown vehicle")
        return get_vehicle(vehicle_id, db)


def list_removed_vehicles() -> list[dict]:
    with store.connect() as db:
        rows = db.execute("""
            SELECT v.vehicle_id, v.display_name, v.created_at, v.removed_at,
              (SELECT r.received_at FROM v1_records r WHERE r.vehicle_id=v.vehicle_id
                ORDER BY r.ingest_seq DESC LIMIT 1) AS last_received_at
            FROM v1_vehicles v WHERE v.removed_at IS NOT NULL
            ORDER BY v.removed_at DESC, v.vehicle_id""").fetchall()
    return [{"vehicle_id": str(r["vehicle_id"]), "display_name": r["display_name"],
             "created_at": _iso(r["created_at"]), "removed_at": _iso(r["removed_at"]),
             "last_received_at": _iso(r["last_received_at"])} for r in rows]


def remove_vehicle(vehicle_id: UUID) -> dict:
    """Hide the vehicle, cancel its unused pairing codes and revoke its devices, atomically."""
    with store.connect() as db:
        row = db.execute("UPDATE v1_vehicles SET removed_at=now() WHERE vehicle_id=%s"
                         " AND removed_at IS NULL RETURNING removed_at", (vehicle_id,)).fetchone()
        if not row:
            raise InventoryError("not_found", "Unknown vehicle")
        # Codes first: this waits for a pairing in progress, whose device is then revoked below.
        codes = db.execute("""UPDATE v1_enrollment_codes SET revoked_at=now()
            WHERE vehicle_id=%s AND consumed_at IS NULL AND revoked_at IS NULL""",
                           (vehicle_id,)).rowcount
        devices = db.execute("UPDATE v1_devices SET revoked_at=now()"
                             " WHERE vehicle_id=%s AND revoked_at IS NULL", (vehicle_id,)).rowcount
    return {"vehicle_id": str(vehicle_id), "removed_at": _iso(row["removed_at"]),
            "revoked_devices": devices, "revoked_codes": codes}


def restore_vehicle(vehicle_id: UUID) -> dict:
    """Show the vehicle again. Its devices stay revoked (permanent in v1): pair them again."""
    with store.connect() as db:
        done = db.execute("UPDATE v1_vehicles SET removed_at=NULL WHERE vehicle_id=%s"
                          " AND removed_at IS NOT NULL RETURNING vehicle_id", (vehicle_id,)).fetchone()
        if not done:
            raise InventoryError("not_found", "Unknown vehicle")
        return get_vehicle(vehicle_id, db)


def list_devices(vehicle_ids: frozenset[UUID], vehicle_id: UUID | None = None,
                 state: str = "all") -> list[dict]:
    if state not in DEVICE_STATES:
        raise InventoryError("invalid_request", "state must be active, revoked or all")
    scope = [v for v in vehicle_ids if vehicle_id is None or v == vehicle_id]
    if vehicle_id is not None and not scope:
        raise InventoryError("not_found", "Unknown vehicle")
    if not scope:
        return []
    with store.connect() as db:
        rows = db.execute("""
            SELECT d.device_id, d.vehicle_id, d.display_name,
                   v.display_name AS vehicle_display_name, d.created_at, d.revoked_at,
                   d.plan_delivery_mode, d.registered_by, s.received_at AS last_status_at,
                   (SELECT max(r.created_at) FROM v1_runs r
                     WHERE r.device_id=d.device_id) AS last_run_at
            FROM v1_devices d JOIN v1_vehicles v ON v.vehicle_id=d.vehicle_id
            LEFT JOIN v1_device_status s ON s.device_id=d.device_id
            WHERE d.vehicle_id = ANY(%s)
              AND (%s = 'all' OR (%s = 'active') = (d.revoked_at IS NULL))
            ORDER BY (d.revoked_at IS NOT NULL), d.created_at DESC, d.device_id
        """, (scope, state, state)).fetchall()
    return [{
        "device_id": str(r["device_id"]),
        "vehicle_id": str(r["vehicle_id"]),
        "vehicle_display_name": r["vehicle_display_name"],
        "display_name": r["display_name"],
        "state": "revoked" if r["revoked_at"] else "active",
        "created_at": _iso(r["created_at"]),
        "revoked_at": _iso(r["revoked_at"]),
        "last_status_at": _iso(r["last_status_at"]),
        "last_run_at": _iso(r["last_run_at"]),
        "registered_by": r["registered_by"],
        "plan_delivery": "simulated" if r["plan_delivery_mode"] == "simulated" else "disabled",
    } for r in rows]


def device_vehicle(device_id: UUID) -> UUID | None:
    with store.connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_devices WHERE device_id=%s",
                         (device_id,)).fetchone()
    return row["vehicle_id"] if row else None


def rename_device(device_id: UUID, display_name) -> dict:
    """Set the device's name; None clears it. Works for revoked devices too (past recordings)."""
    name = None if display_name is None else normalize_display_name(display_name)
    with store.connect() as db:
        done = db.execute("UPDATE v1_devices SET display_name=%s WHERE device_id=%s"
                          " RETURNING device_id", (name, device_id)).fetchone()
    if not done:
        raise InventoryError("not_found", "Unknown device")
    return {"device_id": str(device_id), "display_name": name}
