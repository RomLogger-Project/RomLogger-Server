"""MockDisplayService: DB-free stand-in for the MCP mock backend. It has no device."""
from uuid import UUID

from ..measurement.errors import PlanError
from ..measurement.service import _require
from .service import _refused


class MockDisplayService:
    def __init__(self, vehicle_ids):
        self._vehicles = set(vehicle_ids)

    def _check(self, principal, role, vehicle_id) -> UUID:
        vid = _require(principal, role, vehicle_id)
        if vid not in self._vehicles:
            raise PlanError("not_found", "Vehicle not found")
        return vid

    def request_display_change(self, principal, vehicle_id, **_):
        self._check(principal, "planner", vehicle_id)
        return _refused("no_permitted_device")

    def get_display_status(self, principal, vehicle_id, display_request_id=None):
        self._check(principal, "reader", vehicle_id)
        if display_request_id is not None:
            raise PlanError("not_found", "Display request not found")
        return {"request": None, "last_reported_display": None}
