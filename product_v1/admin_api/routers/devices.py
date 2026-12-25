"""W3: devices (contract docs/interfaces/admin_api_v1.md §4).

Revocation reuses ``credentials.revoke_device`` (permanent, idempotent, no data
deletion). There is deliberately no token issue/rotate/list endpoint here.
Whether a device may receive remote changes is the owner's choice per device.
"""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import StrictBool

from ... import credentials, vehicles
from ...measurement import approval
from ...principal import Principal
from ..auth import require_manager
from ..errors import AdminHTTPError, conflict, not_found
from .common import Body, audited, deny
from .vehicles import inventory_error

router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_manager)])


class RevokeBody(Body):
    confirm_device_id: UUID


class RemoteChangesBody(Body):
    allowed: StrictBool


class DeviceNameBody(Body):
    display_name: str | None


@router.get("/devices")
def list_devices(vehicle_id: UUID | None = None,
                 state: Literal["active", "revoked", "all"] = "all",
                 p: Principal = Depends(require_manager)):
    try:
        return {"devices": vehicles.list_devices(p.vehicle_ids, vehicle_id, state)}
    except vehicles.InventoryError as exc:
        raise inventory_error(exc) from None


@router.post("/devices/{device_id}/revoke")
def revoke_device(device_id: UUID, body: RevokeBody, p: Principal = Depends(require_manager)):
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


@router.post("/devices/{device_id}/remote-changes")
def set_remote_changes(device_id: UUID, body: RemoteChangesBody, p: Principal = Depends(require_manager)):
    vid = vehicles.device_vehicle(device_id)
    if vid is None or not p.may_access(vid):
        raise deny(p, "device.remote_changes", "device", device_id, not_found("端末"))
    approval.set_device_delivery_mode(p, device_id, body.allowed)
    audited(p, "device.remote_changes", "device", device_id, "ok")
    return {"device_id": str(device_id), "allowed": body.allowed}


@router.post("/devices/{device_id}/display-name")
def rename_device(device_id: UUID, body: DeviceNameBody, p: Principal = Depends(require_manager)):
    vid = vehicles.device_vehicle(device_id)
    if vid is None or not p.may_access(vid):
        raise deny(p, "device.rename", "device", device_id, not_found("端末"))
    try:
        result = vehicles.rename_device(device_id, body.display_name)
    except vehicles.InventoryError as exc:
        raise deny(p, "device.rename", "device", device_id, inventory_error(exc)) from None
    audited(p, "device.rename", "device", device_id, "ok")
    return result
