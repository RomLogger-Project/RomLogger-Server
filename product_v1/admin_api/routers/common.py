"""Small helpers shared by the W3 routers (no business rules here)."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from ...principal import Principal
from .. import audit
from ..errors import AdminHTTPError, audit_failed, not_found


class Body(BaseModel):
    """Request bodies reject unknown fields (contract §1)."""
    model_config = ConfigDict(extra="forbid")


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def visible_vehicle(p: Principal, vehicle_id: UUID, what: str = "車両") -> UUID:
    if not p.may_access(vehicle_id):
        raise not_found(what)
    return vehicle_id


def audited(p: Principal, action: str, kind: str, target, result: str) -> None:
    try:
        audit.record_new(p, action, kind, target, result)
    except audit.AuditError as exc:
        raise audit_failed() from exc


def deny(p: Principal, action: str, kind: str, target, exc: AdminHTTPError) -> AdminHTTPError:
    """Audit a refused change, then return the error to raise."""
    audited(p, action, kind, target, audit.result_for(exc.code))
    return exc

