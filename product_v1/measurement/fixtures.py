"""MockPlanService: synthetic, DB-free stand-in for the §4 functions (contract §5).

Fictional UUIDs and parameters only. Enforces the same role/vehicle checks and
error codes as the real service so the product MCP can be tested before
integration. It never approves or delivers anything.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from ..principal import Principal
from .direct import _refused
from .errors import PlanError
from .service import LIMITS, _public_limits

SYNTHETIC_VEHICLE_ID = UUID("00000000-0000-4000-8000-0000000000c1")
SYNTHETIC_SNAPSHOT_ID = UUID("00000000-0000-4000-8000-0000000000c2")

_PARAMS = [
    {"parameter_id": "P8", "name": "Engine speed", "unit": "rpm", "sensor_kind": "ecu",
     "availability": "verified_readable", "verified": True, "max_rate_hz": 20.0},
    {"parameter_id": "P9", "name": "Vehicle speed", "unit": "km/h", "sensor_kind": "ecu",
     "availability": "possibly_supported", "verified": False, "max_rate_hz": 20.0},
    {"parameter_id": "gnss.speed", "name": "gnss.speed", "unit": "m/s",
     "sensor_kind": "gnss", "availability": "defined", "verified": False,
     "max_rate_hz": 20.0},
]


class MockPlanService:
    def __init__(self, vehicle_ids=(SYNTHETIC_VEHICLE_ID,)):
        self._vehicles = set(vehicle_ids)
        self._plans = {}

    def _check(self, principal, role, vehicle_id):
        if not isinstance(principal, Principal):
            raise PlanError("forbidden", "Caller identity required")
        vid = vehicle_id if isinstance(vehicle_id, UUID) else UUID(str(vehicle_id))
        if not principal.may_access(vid) or vid not in self._vehicles:
            raise PlanError("not_found", "Vehicle not found")
        if not (principal.has_role(role) or (role == "reader" and (
                principal.has_role("planner") or principal.has_role("approver")))):
            raise PlanError("forbidden", "Role not permitted")
        return vid

    def list_plannable_parameters(self, principal, vehicle_id, sensor_kind=None):
        self._check(principal, "reader", vehicle_id)
        params = [dict(p) for p in _PARAMS
                  if sensor_kind is None or p["sensor_kind"] == sensor_kind]
        return {"parameters": params, "limits": _public_limits(),
                "capability_snapshot_id": str(SYNTHETIC_SNAPSHOT_ID)}

    def create_plan_draft(self, principal, vehicle_id, purpose, parameters,
                          base_plan_revision_id=None, expires_in_seconds=None):
        vid = self._check(principal, "planner", vehicle_id)
        if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 500:
            raise PlanError("invalid_argument", "Purpose must be 1-500 characters",
                            {"field": "purpose"})
        if not isinstance(parameters, list) or not parameters:
            raise PlanError("invalid_argument", "At least one parameter required",
                            {"field": "parameters"})
        known = {p["parameter_id"]: p for p in _PARAMS}
        problems = []
        for item in parameters:
            p = known.get(item.get("parameter_id"))
            if p is None:
                problems.append({"severity": "error", "code": "UNKNOWN_PARAMETER",
                                 "parameter_id": item.get("parameter_id")})
            elif not p["verified"]:
                problems.append({"severity": "warning", "code": "UNVERIFIED_CAPABILITY",
                                 "parameter_id": p["parameter_id"],
                                 "availability": p["availability"]})
        if len(parameters) > LIMITS["max_parameters"]:
            problems.append({"severity": "error", "code": "TOO_MANY_PARAMETERS",
                             "sensor_kind": "ecu", "count": len(parameters),
                             "max_parameters": LIMITS["max_parameters"]})
        plan_id, task_id = uuid4(), uuid4()
        ok = not any(p["severity"] == "error" for p in problems)
        self._plans[plan_id] = {"vehicle_id": vid, "task_id": task_id,
                                "created": datetime.now(timezone.utc),
                                "expires": int(expires_in_seconds or 3600)}
        return {"task_id": str(task_id), "plan_revision_id": str(plan_id),
                "revision_number": 1, "state": "draft",
                "content_hash": "0" * 64,
                "validation": {"ok": ok, "problems": problems},
                "approval": {"required": True, "state": "pending"}}

    def request_measurement_change(self, principal, vehicle_id, purpose, parameters,
                                   device_id=None, expires_in_seconds=None):
        self._check(principal, "planner", vehicle_id)
        # Synthetic data only: there is no device to deliver to.
        return _refused("no_permitted_device")

    def get_plan_status(self, principal, vehicle_id, plan_revision_id):
        vid = self._check(principal, "reader", vehicle_id)
        pid = UUID(str(plan_revision_id))
        plan = self._plans.get(pid)
        if plan is None or plan["vehicle_id"] != vid:
            raise PlanError("not_found", "Plan revision not found")
        expired = plan["created"] + timedelta(seconds=plan["expires"]) <= datetime.now(timezone.utc)
        return {"plan_revision_id": str(pid), "task_id": str(plan["task_id"]),
                "state": "expired" if expired else "draft",
                "approval": {"state": "expired" if expired else "pending",
                             "approval_scope_id": None, "expires_at": None},
                "commands": []}
