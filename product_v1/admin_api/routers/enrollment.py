"""W3: one-time pairing codes (contract docs/interfaces/admin_api_v1.md §5).

Thin wrapper over ``product_v1.enrollment`` (#101): expiry, single use, supersede on
re-issue, HMAC-only storage and the anonymous exchange are unchanged. The plaintext
code appears only in the 201 body of the issue call; it is never logged or audited.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from ... import enrollment
from ...principal import Principal
from ..auth import AdminPrincipal, require_manager
from ..errors import AdminHTTPError, bad_request, enrollment_unavailable, not_found
from .common import Body, audited, deny, visible_vehicle

router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_manager)])


class IssueBody(Body):
    vehicle_id: UUID
    ttl_seconds: int = Field(default=enrollment.DEFAULT_TTL_SECONDS,
                             ge=enrollment.MIN_TTL_SECONDS, le=enrollment.MAX_TTL_SECONDS,
                             strict=True)


class EmptyBody(Body):
    pass


@router.post("/enrollment-codes", status_code=201)
def issue_code(body: IssueBody, p: AdminPrincipal = Depends(require_manager)):
    vid = body.vehicle_id
    try:
        visible_vehicle(p, vid)
        if not enrollment.enabled():
            raise enrollment_unavailable()
        try:
            issued = enrollment.issue_code(vid, body.ttl_seconds, issued_by=p.user_id)
        except enrollment.AdminError:
            # Unknown vehicle (raced) or allocation failure; message never carries values.
            raise bad_request("ペアリングコードを発行できませんでした", code="invalid_request") from None
    except AdminHTTPError as exc:
        raise deny(p, "enrollment_code.issue", "vehicle", vid, exc) from None
    audited(p, "enrollment_code.issue", "vehicle", vid, "ok")
    return issued


@router.get("/vehicles/{vehicle_id}/enrollment-codes")
def code_status(vehicle_id: UUID, limit: int = Query(default=10, ge=1, le=100),
                p: Principal = Depends(require_manager)):
    visible_vehicle(p, vehicle_id)
    try:
        return enrollment.vehicle_status(vehicle_id, limit)
    except enrollment.AdminError:
        raise not_found("車両") from None


@router.post("/vehicles/{vehicle_id}/enrollment-codes/revoke")
def revoke_codes(vehicle_id: UUID, _body: EmptyBody, p: Principal = Depends(require_manager)):
    try:
        visible_vehicle(p, vehicle_id)
    except AdminHTTPError as exc:
        raise deny(p, "enrollment_code.revoke_pending", "vehicle", vehicle_id, exc) from None
    result = enrollment.revoke_pending(vehicle_id)
    audited(p, "enrollment_code.revoke_pending", "vehicle", vehicle_id, "ok")
    return result
