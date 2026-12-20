"""Minimal synthetic stand-ins for the S2 read model and the S3-C plan service.

Used only with MCP_BACKEND=mock (Step A, CI, local demos) until the real
``product_v1.read_model`` / ``product_v1.measurement`` packages are merged into
the integration branch. Shapes follow docs/interfaces/server_s2_s4_shared_contracts.md
§3/§4. All data is synthetic: fictitious UUIDs, ``Synthetic vehicle N``, no
location values. Every function re-checks role and vehicle scope (defence in
depth; the MCP layer checks too).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

ERROR_CODES = frozenset({"not_found", "forbidden", "invalid_argument", "limit_exceeded",
                         "invalid_cursor", "unsupported", "timeout", "unavailable"})

VEHICLE_1 = UUID("00000000-0000-4000-8000-0000000000a1")
VEHICLE_2 = UUID("00000000-0000-4000-8000-0000000000a2")
RUN_1 = "00000000-0000-4000-8000-0000000000b1"
SEGMENT_1 = "00000000-0000-4000-8000-0000000000c1"
PROFILE_1 = "00000000-0000-4000-8000-0000000000d1"
BASE = datetime(2026, 1, 1, tzinfo=UTC)
PARAMS = {
    "engine_speed": ("Engine speed", "rpm"),
    "coolant_temp": ("Coolant temperature", "C"),
}
SAMPLES = [  # synthetic only
    {"seq": i, "at": BASE + timedelta(seconds=i),
     "values": {"engine_speed": 800.0 + 100 * i, "coolant_temp": 80.0 + i}}
    for i in range(10)
]


class MockError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        assert code in ERROR_CODES
        self.code, self.message, self.details = code, message, details or {}
        super().__init__(message)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _vehicle(principal, vehicle_id, role="reader") -> UUID:
    if not principal.has_role(role):
        raise MockError("forbidden", "role not granted")
    try:
        vid = UUID(str(vehicle_id))
    except ValueError:
        raise MockError("invalid_argument", "vehicle_id must be a UUID", {"field": "vehicle_id"})
    if not principal.may_access(vid) or vid not in (VEHICLE_1, VEHICLE_2):
        raise MockError("not_found", "vehicle not found")
    return vid


def _prov():
    return {"source_kind": "synthetic", "sensor_kind": "ecu", "synthetic": True}


def _select(pids, include_synthetic):
    if not include_synthetic:
        return []  # all mock data is synthetic, excluded by default
    return [s for s in SAMPLES]


class MockReadModel:
    def list_vehicles(self, principal):
        if not principal.has_role("reader"):
            raise MockError("forbidden", "role not granted")
        out = []
        for n, vid in enumerate((VEHICLE_1, VEHICLE_2), 1):
            if principal.may_access(vid):
                out.append({"vehicle_id": str(vid), "display_name": f"Synthetic vehicle {n}",
                            "last_received_at": _iso(SAMPLES[-1]["at"]) if vid == VEHICLE_1 else None})
        return {"vehicles": out}

    def get_vehicle_status(self, principal, vehicle_id, parameter_ids=(), window_seconds=60,
                           include_synthetic=False, stale_after_seconds=10.0):
        vid = _vehicle(principal, vehicle_id)
        if len(parameter_ids) > 50:
            raise MockError("limit_exceeded", "too many parameter_ids", {"field": "parameter_ids", "max": 50})
        if not 1 <= window_seconds <= 3600:
            raise MockError("invalid_argument", "window_seconds out of range", {"field": "window_seconds"})
        now = datetime.now(UTC)
        rows = _select(parameter_ids, include_synthetic) if vid == VEHICLE_1 else []
        pids = list(parameter_ids) or list(PARAMS)
        latest, stats = {}, {}
        for pid in pids:
            if pid not in PARAMS or not rows:
                continue
            last = rows[-1]
            age = (now - last["at"]).total_seconds()
            latest[pid] = {"value": last["values"][pid], "unit": PARAMS[pid][1], "missing_reason": None,
                           **_prov(), "captured_at": _iso(last["at"]), "received_at": _iso(last["at"]),
                           "age_seconds": age, "stale": age > stale_after_seconds,
                           "stale_after_seconds": stale_after_seconds,
                           "record_id": f"mock-{last['seq']}", "run_id": RUN_1, "segment_id": SEGMENT_1,
                           "profile_revision_id": PROFILE_1, "sequence": last["seq"]}
        return {"vehicle_id": str(vid), "server_time": _iso(now), "device": None, "latest": latest,
                "window_stats": stats,
                "notes": ["synthetic mock backend; window_stats empty because data is older than the window"]}

    def list_parameters(self, principal, vehicle_id, sensor_kind=None, include_synthetic=False):
        vid = _vehicle(principal, vehicle_id)
        if vid != VEHICLE_1 or not include_synthetic or sensor_kind not in (None, "ecu"):
            return {"parameters": []}
        return {"parameters": [
            {"parameter_id": pid, "name": name, "unit": unit, "sensor_kind": "ecu",
             "profile_revision_ids": [PROFILE_1], "units_seen": [unit],
             "last_captured_at": _iso(SAMPLES[-1]["at"]), "capability_availability": None}
            for pid, (name, unit) in PARAMS.items()]}

    def list_measurement_runs(self, principal, vehicle_id, limit=50, cursor=None, include_synthetic=False, **scope):
        vid = _vehicle(principal, vehicle_id)
        if not 1 <= limit <= 200:
            raise MockError("invalid_argument", "limit out of range", {"field": "limit"})
        if cursor is not None:
            raise MockError("invalid_cursor", "cursor not recognised")
        runs = [] if vid != VEHICLE_1 or not include_synthetic else [{
            "run_id": RUN_1, "device_id": "00000000-0000-4000-8000-0000000000e1",
            "first_captured_at": _iso(SAMPLES[0]["at"]), "last_captured_at": _iso(SAMPLES[-1]["at"]),
            "observation_count": len(SAMPLES),
            "segments": [{"segment_id": SEGMENT_1, "profile_revision_id": PROFILE_1, "sensor_kind": "ecu"}]}]
        return {"runs": runs, "next_cursor": None}

    def _rows(self, vid, select, include_synthetic, where, anchor):
        if where is not None or anchor is not None:
            raise MockError("unsupported", "where/anchor are not part of the MVP")
        pids = (select or {}).get("parameter_ids") or []
        if not 1 <= len(pids) <= 50:
            raise MockError("invalid_argument", "select.parameter_ids needs 1..50 ids",
                            {"field": "select.parameter_ids"})
        rows = _select(pids, include_synthetic) if vid == VEHICLE_1 else []
        return pids, rows

    def query_telemetry(self, principal, vehicle_id, select, scope=None, filters=None,
                        include_synthetic=False, order=None, limit=1000, cursor=None, where=None, anchor=None):
        vid = _vehicle(principal, vehicle_id)
        if not 1 <= limit <= 5000:
            raise MockError("limit_exceeded", "limit must be 1..5000", {"field": "limit", "max": 5000})
        if cursor is not None:
            raise MockError("invalid_cursor", "cursor not recognised")
        pids, rows = self._rows(vid, select, include_synthetic, where, anchor)
        if (order or {}).get("direction") == "desc":
            rows = list(reversed(rows))
        page = rows[:limit]
        out = [{"record_id": f"mock-{s['seq']}", "captured_at": _iso(s["at"]), "received_at": _iso(s["at"]),
                "run_id": RUN_1, "segment_id": SEGMENT_1, "profile_revision_id": PROFILE_1,
                "sequence": s["seq"], **_prov(),
                "values": {p: ({"value": s["values"][p], "unit": PARAMS[p][1], "missing_reason": None}
                               if p in PARAMS else {"value": None, "unit": None, "missing_reason": "not_in_profile"})
                           for p in pids}} for s in page]
        return {"columns": ["record_id", "captured_at", *pids], "rows": out, "returned": len(out),
                "limit": limit, "next_cursor": None, "truncated": len(rows) > limit,
                "snapshot_reference": "mock-snapshot",
                "quality": {"contains_synthetic": bool(out), "unit_conflicts": []}}

    def get_telemetry_stats(self, principal, vehicle_id, select, scope=None, filters=None,
                            include_synthetic=False, where=None, anchor=None):
        vid = _vehicle(principal, vehicle_id)
        pids, rows = self._rows(vid, select, include_synthetic, where, anchor)
        stats = {}
        for p in pids:
            vals = [s["values"][p] for s in rows if p in PARAMS]
            if vals:
                stats[p] = [{"unit": PARAMS[p][1], "profile_revision_ids": [PROFILE_1], "count": len(vals),
                             "min": min(vals), "max": max(vals), "mean": sum(vals) / len(vals),
                             "first_captured_at": _iso(rows[0]["at"]), "last_captured_at": _iso(rows[-1]["at"])}]
        return {"stats": stats, "quality": {"contains_synthetic": bool(stats), "unit_conflicts": []}}


class MockPlanService:
    def __init__(self):
        self._plans: dict[str, dict] = {}

    def list_plannable_parameters(self, principal, vehicle_id, sensor_kind=None):
        _vehicle(principal, vehicle_id)
        return {"parameters": [
            {"parameter_id": pid, "name": name, "unit": unit, "sensor_kind": "ecu",
             "availability": "observed", "verified": False, "max_rate_hz": None}
            for pid, (name, unit) in PARAMS.items()],
            "limits": {"max_parameters": 20, "max_rate_hz": 10}, "capability_snapshot_id": None}

    def create_plan_draft(self, principal, vehicle_id, purpose, parameters,
                          base_plan_revision_id=None, expires_in_seconds=86400):
        vid = _vehicle(principal, vehicle_id, role="planner")
        if not purpose or len(purpose) > 500:
            raise MockError("invalid_argument", "purpose must be 1..500 chars", {"field": "purpose"})
        problems = [{"parameter_id": p.get("parameter_id"), "problem": "unknown_parameter"}
                    for p in parameters if p.get("parameter_id") not in PARAMS]
        rev = str(uuid.uuid4())
        plan = {"task_id": str(uuid.uuid4()), "plan_revision_id": rev, "revision_number": 1, "state": "draft",
                "validation": {"ok": not problems, "problems": problems},
                "approval": {"required": True, "state": "pending"}}
        self._plans[rev] = {"vehicle_id": vid, **plan}
        return plan

    def get_plan_status(self, principal, vehicle_id, plan_revision_id):
        vid = _vehicle(principal, vehicle_id)
        plan = self._plans.get(str(plan_revision_id))
        if not plan or plan["vehicle_id"] != vid:
            raise MockError("not_found", "plan not found")
        return {"plan_revision_id": plan["plan_revision_id"], "task_id": plan["task_id"], "state": "draft",
                "approval": {"state": "pending", "approval_scope_id": None, "expires_at": None},
                "commands": []}
