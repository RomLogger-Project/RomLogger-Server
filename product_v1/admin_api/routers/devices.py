"""W3: devices (contract docs/interfaces/admin_api_v1.md §4).

Revocation reuses ``credentials.revoke_device`` (permanent, idempotent, no data
deletion). There is deliberately no token issue/rotate/list endpoint here.
"""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from ... import credentials, vehicles
from ...principal import Principal
from ..auth import require_owner
from ..errors import AdminHTTPError, conflict, not_found
from .common import Body, audited, deny
from .vehicles import inventory_error

router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_owner)])


class RevokeBody(Body):
    confirm_device_id: UUID


@router.get("/devices")
def list_devices(vehicle_id: UUID | None = None,
                 state: Literal["active", "revoked", "all"] = "all",
                 p: Principal = Depends(require_owner)):
    try:
        return {"devices": vehicles.list_devices(p.vehicle_ids, vehicle_id, state)}
    except vehicles.InventoryError as exc:
        raise inventory_error(exc) from None


@router.post("/devices/{device_id}/revoke")
def revoke_device(device_id: UUID, body: RevokeBody, p: Principal = Depends(require_owner)):
    try:
        if body.confirm_device_id != device_id:
            raise conflict("確認用の端末 ID が一致しません")
        vid = vehicles.device_vehicle(device_id)
        if vid is None or not p.may_access(vid):
            raise not_found("端末")
        result = credentials.revoke_device(device_id)
    except AdminHTTPError as exc:
        raise deny(p, "device.revoke", "device", device_id, exc) from None
    except credentials.UnknownDevice:
        raise deny(p, "device.revoke", "device", device_id, not_found("端末")) from None
    audited(p, "device.revoke", "device", device_id, "ok")
    return result
