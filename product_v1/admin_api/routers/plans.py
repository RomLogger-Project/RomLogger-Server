"""Measurement plan management routes (W4-A, #128). Contract: docs/interfaces/admin_api_v1_plans.md.

A thin HTTP layer over the canonical measurement rules:
- ``measurement.service``  : plannable parameters, immutable drafts (also used by MCP/CLI)
- ``measurement.direct``   : validated change request, queued at once (daily use, M3.1)
- ``measurement.approval`` : explicit approval with the 12-hex content-hash restatement,
                             reject, revoke, issuance to a permitted device
- ``measurement.review``   : list / detail data for human review

No validation, state transition or authorization rule is re-implemented here. The
request body is parsed only into keyword arguments; the service functions check
types, ranges, roles, vehicle scope, state and expiry, and raise ``PlanError``.
Permitting plan delivery for a device (simulated-device) stays CLI-only.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ...measurement import approval, direct, review, service
from ...measurement.errors import PlanError
from ...principal import Principal
from ..auth import require_owner

from .. import audit as _audit_mod
from ..audit import TARGET_RE as _TARGET_RE

log = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_owner)])

STATUS = {"not_found": 404, "forbidden": 403, "invalid_argument": 422, "limit_exceeded": 422,
          "invalid_cursor": 422, "conflict": 409, "unsupported": 501, "timeout": 504,
          "unavailable": 503}
MAX_BODY = 64 * 1024
TARGET = "plan_revision"


def _error(exc: PlanError) -> JSONResponse:
    # PlanError messages/details are safe by contract (no SQL, tokens or locations).
    return JSONResponse({"error": {"code": exc.code, "message": exc.message,
                                   "details": exc.details}},
                        status_code=STATUS.get(exc.code, 500))


def _bad(message: str, field: str | None = None) -> JSONResponse:
    return _error(PlanError("invalid_argument", message, {"field": field} if field else None))


async def _body(request: Request, allowed: set[str]) -> dict | JSONResponse:
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared[:12]) > MAX_BODY:
        return _error(PlanError("limit_exceeded", "Request body too large"))
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            break
    if len(raw) > MAX_BODY:
        return _error(PlanError("limit_exceeded", "Request body too large"))
    try:
        data = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        return _bad("Body must be a JSON object")
    if not isinstance(data, dict):
        return _bad("Body must be a JSON object")
    extra = sorted(set(data) - allowed)
    if extra:
        return _bad("Unknown field", extra[0])
    r = data.get("reason")
    if r is not None and (not isinstance(r, str) or len(r) > 500):
        return _bad("reason must be text of at most 500 characters", "reason")
    return data


def _audit(principal: Principal, action: str, target_id: str, result: str,
           kind: str = TARGET) -> bool:
    """Best-effort admin audit after the operation's own transaction.

    The measurement tables already record decided_by/approved_by atomically; this
    is the management API's operation log. Returns False when it could not be
    written so the response can say so instead of hiding it.
    """
    # A malformed path id (rejected attempt) is still logged, without the raw value.
    tid = target_id if target_id and _TARGET_RE.fullmatch(str(target_id)) else None
    try:
        _audit_mod.record_new(principal, action, kind, tid, result)
        return True
    except Exception:  # noqa: BLE001 - never mask the committed operation's result
        log.warning("admin audit write failed for %s", action)
        return False


async def _mutate(principal: Principal, action: str, target_id: str, fn, *args, **kwargs):
    try:
        result = await run_in_threadpool(fn, *args, **kwargs)
    except PlanError as exc:
        await run_in_threadpool(_audit, principal, action, target_id, "denied:" + exc.code)
        return _error(exc)
    result["audit_recorded"] = await run_in_threadpool(_audit, principal, action, target_id, "ok")
    return result


async def _read(fn, *args, **kwargs):
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except PlanError as exc:
        return _error(exc)


# ------------------------------------------------------------------ reads

@router.get("/vehicles/{vehicle_id}/plannable-parameters")
async def plannable_parameters(vehicle_id: str, sensor_kind: str | None = None,
                               p: Principal = Depends(require_owner)):
    return await _read(service.list_plannable_parameters, p, vehicle_id, sensor_kind)


@router.get("/plans")
async def list_plans(vehicle_id: str | None = None, state: str | None = None,
                     limit: str = "50", p: Principal = Depends(require_owner)):
    if not (limit.isdecimal() and limit.isascii() and len(limit) <= 3):
        return _bad("limit must be an integer", "limit")
    return await _read(review.list_plans, p, vehicle_id, state, int(limit))


@router.get("/plans/{plan_revision_id}")
async def plan_detail(plan_revision_id: str, p: Principal = Depends(require_owner)):
    return await _read(review.plan_detail, p, plan_revision_id)


# ------------------------------------------------------------------ writes (POST + JSON only)

@router.post("/plans")
async def create_draft(request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"vehicle_id", "purpose", "parameters", "base_plan_revision_id",
                              "expires_in_seconds"})
    if isinstance(b, JSONResponse):
        return b
    try:
        result = await run_in_threadpool(
            service.create_plan_draft, p, b.get("vehicle_id"), b.get("purpose"),
            b.get("parameters"), b.get("base_plan_revision_id"),
            b.get("expires_in_seconds", 3600))
    except PlanError as exc:
        target = b.get("base_plan_revision_id")
        await run_in_threadpool(_audit, p, "plan.draft",
                                str(target) if isinstance(target, str) and len(target) <= 64
                                else None, "denied:" + exc.code)
        return _error(exc)
    result["audit_recorded"] = await run_in_threadpool(
        _audit, p, "plan.draft", result["plan_revision_id"], "ok")
    return JSONResponse(result, status_code=201)


@router.post("/plans/apply")
async def apply_change(request: Request, p: Principal = Depends(require_owner)):
    """M3.1 #154: validate and queue in one step. A refusal is a 200 with accepted=false."""
    b = await _body(request, {"vehicle_id", "purpose", "parameters", "device_id",
                              "expires_in_seconds"})
    if isinstance(b, JSONResponse):
        return b
    try:
        result = await run_in_threadpool(
            direct.request_measurement_change, p, b.get("vehicle_id"), b.get("purpose"),
            b.get("parameters"), b.get("device_id"),
            b.get("expires_in_seconds", direct.DEFAULT_SECONDS))
    except PlanError as exc:
        await run_in_threadpool(_audit, p, "plan.apply", None, "denied:" + exc.code)
        return _error(exc)
    result["audit_recorded"] = await run_in_threadpool(
        _audit, p, "plan.apply", result.get("plan_revision_id"),
        "ok" if result["accepted"] else "denied:" + result["reason"])
    return result


@router.post("/plans/{plan_revision_id}/approve")
async def approve(plan_revision_id: str, request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"confirm_hash", "approval_seconds", "accept_unverified", "reason"})
    if isinstance(b, JSONResponse):
        return b
    if "confirm_hash" not in b:
        return _bad("confirm_hash is required", "confirm_hash")
    if not isinstance(b.get("accept_unverified", False), bool):
        return _bad("accept_unverified must be a boolean", "accept_unverified")
    return await _mutate(p, "plan.approve", plan_revision_id, approval.approve_plan, p,
                         plan_revision_id, b["confirm_hash"], b.get("approval_seconds", 3600),
                         b.get("accept_unverified", False), _reason(b))


@router.post("/plans/{plan_revision_id}/reject")
async def reject(plan_revision_id: str, request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"reason"})
    if isinstance(b, JSONResponse):
        return b
    return await _mutate(p, "plan.reject", plan_revision_id, approval.reject_plan, p,
                         plan_revision_id, _reason(b))


@router.post("/plans/{plan_revision_id}/revoke")
async def revoke(plan_revision_id: str, request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"reason"})
    if isinstance(b, JSONResponse):
        return b
    return await _mutate(p, "plan.revoke", plan_revision_id, approval.revoke_approval, p,
                         plan_revision_id, _reason(b))


@router.post("/plans/{plan_revision_id}/issue")
async def issue(plan_revision_id: str, request: Request, p: Principal = Depends(require_owner)):
    b = await _body(request, {"device_id", "expires_in_seconds", "expected_profile_revision_id"})
    if isinstance(b, JSONResponse):
        return b
    if "device_id" not in b:
        return _bad("device_id is required", "device_id")
    return await _mutate(p, "plan.issue", plan_revision_id, approval.issue_apply_command, p,
                         plan_revision_id, b["device_id"], b.get("expires_in_seconds", 900),
                         b.get("expected_profile_revision_id"))


def _reason(b: dict):
    """Free text stored with the decision (checked in _body; DB caps it at 500)."""
    r = " ".join((b.get("reason") or "").split())
    return r or None
