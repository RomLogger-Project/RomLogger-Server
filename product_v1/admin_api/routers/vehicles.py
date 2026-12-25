"""W3: vehicles (contract docs/interfaces/admin_api_v1.md §3)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from ... import vehicles
from ...principal import Principal
from ..auth import AdminPrincipal, require_manager, require_owner
from ..errors import AdminHTTPError, bad_request, conflict, not_found
from .common import Body, audited, deny, visible_vehicle

router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_manager)])


class NameBody(Body):
    display_name: str


class RemoveBody(Body):
    confirm_vehicle_id: UUID


class EmptyBody(Body):
    pass


def inventory_error(exc: vehicles.InventoryError, what: str = "車両") -> AdminHTTPError:
    return not_found(what) if exc.code == "not_found" else bad_request(str(exc))


@router.get("/vehicles")
def list_vehicles(p: Principal = Depends(require_manager)):
    return {"vehicles": vehicles.list_vehicles(p.vehicle_ids)}


@router.get("/vehicles/removed")   # before /{vehicle_id}
def list_removed_vehicles(_p: Principal = Depends(require_owner)):   # not limited to vehicle_ids
    return {"vehicles": vehicles.list_removed_vehicles()}


@router.get("/vehicles/{vehicle_id}")
def get_vehicle(vehicle_id: UUID, p: Principal = Depends(require_manager)):
    visible_vehicle(p, vehicle_id)
    try:
        return vehicles.get_vehicle(vehicle_id)
    except vehicles.InventoryError as exc:
        raise inventory_error(exc) from None


@router.post("/vehicles", status_code=201)
def create_vehicle(body: NameBody, p: AdminPrincipal = Depends(require_manager)):
    try:
        created = vehicles.create_vehicle(body.display_name, None if p.owner else p.user_id)
    except vehicles.InventoryError as exc:
        raise deny(p, "vehicle.create", "vehicle", None, inventory_error(exc)) from None
    audited(p, "vehicle.create", "vehicle", created["vehicle_id"], "ok")
    return created


@router.post("/vehicles/{vehicle_id}/display-name")
def rename_vehicle(vehicle_id: UUID, body: NameBody, p: Principal = Depends(require_manager)):
    try:
        visible_vehicle(p, vehicle_id)
        renamed = vehicles.rename_vehicle(vehicle_id, body.display_name)
    except AdminHTTPError as exc:
        raise deny(p, "vehicle.rename", "vehicle", vehicle_id, exc) from None
    except vehicles.InventoryError as exc:
        raise deny(p, "vehicle.rename", "vehicle", vehicle_id, inventory_error(exc)) from None
    audited(p, "vehicle.rename", "vehicle", vehicle_id, "ok")
    return renamed


@router.post("/vehicles/{vehicle_id}/remove")
def remove_vehicle(vehicle_id: UUID, body: RemoveBody, p: Principal = Depends(require_owner)):
    try:
        if body.confirm_vehicle_id != vehicle_id:
            raise conflict("確認用の車両 ID が一致しません")
        visible_vehicle(p, vehicle_id)
        result = vehicles.remove_vehicle(vehicle_id)
    except AdminHTTPError as exc:
        raise deny(p, "vehicle.remove", "vehicle", vehicle_id, exc) from None
    except vehicles.InventoryError as exc:
        raise deny(p, "vehicle.remove", "vehicle", vehicle_id, inventory_error(exc)) from None
    audited(p, "vehicle.remove", "vehicle", vehicle_id, "ok")
    return result


@router.post("/vehicles/{vehicle_id}/restore")
def restore_vehicle(vehicle_id: UUID, _body: EmptyBody, p: Principal = Depends(require_owner)):
    try:
        restored = vehicles.restore_vehicle(vehicle_id)
    except vehicles.InventoryError as exc:
        raise deny(p, "vehicle.restore", "vehicle", vehicle_id, inventory_error(exc)) from None
    audited(p, "vehicle.restore", "vehicle", vehicle_id, "ok")
    return restored
