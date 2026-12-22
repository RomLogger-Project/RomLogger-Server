"""Display preset routes (S12, #94). Contract: docs/interfaces/display_delivery_v1.md §8.

A thin layer over ``product_v1.display``, with the plan routes' body limits, error mapping
and audit (``audit_recorded``).
"""
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ... import display
from ...display.service import DEFAULT_SECONDS
from ...measurement.errors import PlanError
from ...principal import Principal
from ..auth import require_owner
from .plans import _audit, _bad, _body, _error, _read

router = APIRouter(prefix="/admin/v1/display", dependencies=[Depends(require_owner)])
TARGET = "display_request"


@router.get("/options")
async def options(vehicle_id: str, p: Principal = Depends(require_owner)):
    return await _read(display.list_display_options, p, vehicle_id)


@router.get("/requests")
async def requests(vehicle_id: str, limit: str = "20", p: Principal = Depends(require_owner)):
    if not (limit.isdecimal() and limit.isascii() and len(limit) <= 3):
        return _bad("limit must be an integer", "limit")
    return await _read(display.list_display_requests, p, vehicle_id, int(limit))


@router.get("/requests/{display_request_id}")
async def status(display_request_id: str, vehicle_id: str, p: Principal = Depends(require_owner)):
    return await _read(display.get_display_status, p, vehicle_id, display_request_id)


@router.post("/requests")
async def request_change(request: Request, p: Principal = Depends(require_owner)):
    """A refusal is a 200 with accepted=false, like plans/apply."""
    b = await _body(request, {"vehicle_id", "preset_id", "widgets", "name", "device_id",
                              "after_plan_revision_id", "expires_in_seconds"})
    if isinstance(b, JSONResponse):
        return b
    try:
        r = await run_in_threadpool(
            display.request_display_change, p, b.get("vehicle_id"), b.get("preset_id"),
            b.get("widgets"), b.get("name"), b.get("after_plan_revision_id"), b.get("device_id"),
            b.get("expires_in_seconds", DEFAULT_SECONDS))
    except PlanError as exc:
        await run_in_threadpool(_audit, p, "display.apply", None, "denied:" + exc.code, TARGET)
        return _error(exc)
    r["audit_recorded"] = await run_in_threadpool(
        _audit, p, "display.apply", r.get("display_request_id"),
        "ok" if r["accepted"] else "denied:" + r["reason"], TARGET)
    return r


@router.post("/requests/{display_request_id}/cancel")
async def cancel(display_request_id: str, request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"vehicle_id"})
    if isinstance(b, JSONResponse):
        return b
    try:
        r = await run_in_threadpool(display.cancel_display_request, p, b.get("vehicle_id"),
                                    display_request_id)
    except PlanError as exc:
        await run_in_threadpool(_audit, p, "display.cancel", display_request_id,
                                "denied:" + exc.code, TARGET)
        return _error(exc)
    r["audit_recorded"] = await run_in_threadpool(_audit, p, "display.cancel",
                                                  display_request_id, "ok", TARGET)
    return r
