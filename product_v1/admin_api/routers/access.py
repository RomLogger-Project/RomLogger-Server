"""Who may use a vehicle (contract docs/interfaces/vehicle_access_v1.md §4).

The list with user names is a read route of the Web Console; here are only the changes.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import StrictBool

from ... import store, vehicle_access
from .. import audit
from ..auth import AdminPrincipal, require_manager
from ..errors import AdminHTTPError, bad_request
from .common import Body, deny, visible_vehicle

router = APIRouter(prefix="/admin/v1/vehicles/{vehicle_id}/access", dependencies=[Depends(require_manager)])

MESSAGES = {"expiry_in_past": "期限には、今より後の日時を指定してください"}


class AccessBody(Body):
    user_id: str
    role: Literal["viewer", "manager"]
    show_position: StrictBool = False
    allow_ai: StrictBool = False
    expires_at: datetime | None = None


class RemoveBody(Body):
    user_id: str


def _change(p: AdminPrincipal, vehicle_id: UUID, action: str, run) -> None:
    try:
        visible_vehicle(p, vehicle_id)
        with store.connect() as db:
            run(db)
            audit.record(db, p, action, "vehicle", vehicle_id, "ok")     # same transaction
    except AdminHTTPError as exc:
        raise deny(p, action, "vehicle", vehicle_id, exc) from None
    except vehicle_access.AccessError as exc:
        http = (AdminHTTPError(403, "forbidden", "車両の管理者を変更できるのはオーナーだけです")
                if exc.code == "forbidden" else bad_request(MESSAGES.get(exc.code, "入力が不正です"), exc.code))
        raise deny(p, action, "vehicle", vehicle_id, http) from None


@router.post("")
def share(vehicle_id: UUID, body: AccessBody, p: AdminPrincipal = Depends(require_manager)):
    _change(p, vehicle_id, "vehicle.share", lambda db: vehicle_access.set_access(
        db, vehicle_id, body.user_id, body.role, body.show_position, body.allow_ai, body.expires_at,
        by_owner=p.owner))
    return {"status": "ok"}


@router.post("/remove")
def unshare(vehicle_id: UUID, body: RemoveBody, p: AdminPrincipal = Depends(require_manager)):
    _change(p, vehicle_id, "vehicle.unshare", lambda db: vehicle_access.remove_access(
        db, vehicle_id, body.user_id, by_owner=p.owner))
    return {"status": "ok"}
