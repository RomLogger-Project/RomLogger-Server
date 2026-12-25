"""Authenticated product MCP server (#70, S3-B).

Separate process from the PoC (``app/``, anonymous synthetic MCP, mcp<2) and
from the product ingest API (``product_v1.api``). Tools are thin adapters over
the read model / plan service contract (docs/interfaces/server_s2_s4_shared_contracts.md):

1. FastMCP verifies the MCP access token (signature/issuer/audience/expiry)
   and the per-tool OAuth scope (``auth=require_scopes``) -> 401/403.
2. ``_principal()`` maps the verified ``iss|sub`` to roles + vehicles from the
   server grant store; nothing from the request body or token roles is used.
3. The adapter checks role + vehicle scope again, calls the backend in a worker
   thread, converts backend errors to safe codes and enforces a response cap.
"""
from __future__ import annotations

import json
import logging
from functools import partial
from typing import Annotated, Any, Literal
from uuid import UUID

import anyio
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import require_scopes
from fastmcp.server.dependencies import get_access_token
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from product_v1.read_model._common import POSITION_IDS

from . import __version__
from .authz import GrantStore, principal_for, subject_from_claims, subject_ref
from .backends import Backends
from .config import SCOPE_PLAN, SCOPE_READ, Settings

log = logging.getLogger("product_mcp")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
SAFE_MESSAGES = {
    "unauthenticated": "authentication required",
    "not_found": "not found",
    "forbidden": "not permitted for this account",
    "invalid_argument": "invalid argument",
    "limit_exceeded": "request or response exceeds a limit; narrow the query or use paging",
    "invalid_cursor": "cursor is invalid or expired; restart the query",
    "unsupported": "not supported in this version",
    "timeout": "query timed out; narrow the query",
    "unavailable": "service temporarily unavailable",
    "position_not_shared": "the position (latitude/longitude) of this vehicle is not shared with this account",
}
# Tools that name parameters but never return measured values.
NAMES_ONLY = {"list_plannable_parameters", "get_plan_status", "get_display_status"}
SAFE_DETAIL_KEYS = {"field", "max", "min", "limit", "supported"}

INSTRUCTIONS = (
    "RomLogger vehicle telemetry (reading, plus changing which items are measured or shown, "
    "and starting the recording). "
    "Values carry unit, captured_at/received_at, freshness and synthetic flags; "
    "missing values are null with missing_reason and are never filled in. "
    "To analyse recorded drives, call check_drive (what was outside the usual range) and get_drive_report "
    "(whole runs in one call) first, then find_moments; "
    "use query_telemetry only for the raw rows of a short time. "
    "Different parameters' latest values may come from different observations (see record_id). "
    "To change what is measured, call apply_measurement_plan once with the wanted items; no separate "
    "approval is needed. It only queues the change: the device fetches and applies it later, so report "
    "success only from get_plan_status (outcome). It never writes to the ECU. "
    "submit_plan_draft only saves a draft and changes nothing. "
    "What the phone in the car SHOWS is separate from what is measured: use apply_display_preset, and "
    "report success only from get_display_status (outcome applied). "
    "To start recording, call start_recording, only when the user asks for it now; report success only "
    "from get_recording_status (outcome started). To change the items AND start, call "
    "apply_measurement_plan first, then start_recording: the change waits until the recording runs."
)


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] = Field(default_factory=list, max_length=50)
    segment_ids: list[str] = Field(default_factory=list, max_length=50)
    from_: str | None = Field(default=None, alias="from", description="ISO 8601 UTC start (inclusive)")
    to: str | None = Field(default=None, description="ISO 8601 UTC end (exclusive)")


class Select(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parameter_ids: list[str] = Field(min_length=1, max_length=80)


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_kinds: list[Literal["ecu", "device_sensor", "synthetic"]] | None = None
    sensor_kinds: list[Literal["ecu", "gnss", "imu"]] | None = None


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parameter_id: str
    op: Literal["<", "<=", ">", ">="]
    value: float


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by: Literal["captured_at"] = "captured_at"
    direction: Literal["asc", "desc"] = "asc"


class PlanParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parameter_id: str = Field(min_length=1, max_length=200)
    rate_hz: float | None = Field(default=None, gt=0, le=100)


class DisplayWidget(BaseModel):
    """Same key names as the phone app's preset JSON."""
    model_config = ConfigDict(extra="forbid")
    parameterId: str = Field(min_length=1, max_length=120)
    label: str | None = Field(default=None, max_length=24)
    unit: str | None = Field(default=None, max_length=32, description="omit unless asked; km/h is possible for gnss.speed")
    style: Literal["ANALOG", "DIGITAL", "BAR"] | None = None
    min: float | None = None
    max: float | None = None
    warnLow: float | None = None
    warnHigh: float | None = None
    decimals: int | None = Field(default=None, ge=0, le=4)
    staleAfterMs: int | None = Field(default=None, ge=500, le=600_000)


def _dump(model: BaseModel | None) -> dict | None:
    return None if model is None else model.model_dump(by_alias=True, exclude_none=True)


def _exc_summary(exc: BaseException) -> str:
    """Exception class (+ SQLSTATE) only: driver messages can carry SQL text and row values
    (e.g. DETAIL: Key (...)=(...)), which must never reach the log (contract §3)."""
    state = getattr(exc, "sqlstate", None)
    return f"error={type(exc).__name__}" + (f" sqlstate={state}" if state else "")


def _err(code: str, details: dict | None = None) -> ToolError:
    body = {"error": {"code": code, "message": SAFE_MESSAGES.get(code, "error")}}
    safe = {k: v for k, v in (details or {}).items() if k in SAFE_DETAIL_KEYS and isinstance(v, (str, int, float))}
    if safe:
        body["error"]["details"] = safe
    return ToolError(json.dumps(body, ensure_ascii=False))


def build_server(settings: Settings, backends: Backends, grants: GrantStore, auth) -> FastMCP:
    mcp = FastMCP("romlogger-product", instructions=INSTRUCTIONS, version=__version__,
                  auth=auth, mask_error_details=True)

    async def _principal():
        token = get_access_token()
        subject = subject_from_claims(token.claims if token else None)
        if subject is None:
            raise _err("unauthenticated")
        try:
            return await anyio.to_thread.run_sync(principal_for, grants, subject, token.claims)
        except Exception as exc:
            log.error("grant lookup failed subject=%s %s", subject_ref(subject), _exc_summary(exc))
            raise _err("unavailable") from None

    async def _call(tool: str, role: str, fn, vehicle_id: str | None, **kwargs) -> dict:
        # Omit unset optionals: the backend applies contract defaults, and e.g. a present
        # ``where`` key (even null) must mean "requested" -> ``unsupported``.
        kwargs = {k: v for k, v in kwargs.items() if v is not None}
        principal = await _principal()
        ref = subject_ref(principal.subject)
        if not principal.has_role(role):
            log.info("deny tool=%s subject=%s reason=role", tool, ref)
            raise _err("forbidden")
        if vehicle_id is not None:
            try:
                vid = UUID(vehicle_id)
            except (ValueError, AttributeError, TypeError):
                raise _err("invalid_argument", {"field": "vehicle_id"}) from None
            if not principal.may_access(vid):
                log.info("deny tool=%s subject=%s reason=vehicle", tool, ref)
                raise _err("not_found")
            principal = principal.for_vehicle(vid)
            if not principal.has_role(role):         # e.g. may only look at this vehicle
                log.info("deny tool=%s subject=%s reason=vehicle_role", tool, ref)
                raise _err("forbidden")
            kwargs["vehicle_id"] = str(vid)
        try:
            result = await anyio.to_thread.run_sync(partial(fn, principal, **kwargs))
        except backends.error_types as exc:
            code = getattr(exc, "code", "unavailable")
            log.info("tool=%s subject=%s error=%s", tool, ref, code)
            raise _err(code if code in SAFE_MESSAGES else "unavailable", getattr(exc, "details", None)) from None
        except ToolError:
            raise
        except Exception as exc:
            log.error("tool=%s subject=%s failed %s", tool, ref, _exc_summary(exc))
            raise _err("unavailable") from None
        text = json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)
        # The read model leaves the position out; this also stops a later tool that forgets to.
        if (vehicle_id is not None and tool not in NAMES_ONLY and principal.hides_position(vid)
                and any(f'"{pid}"' in text for pid in POSITION_IDS)):
            log.error("tool=%s subject=%s withheld: position in the answer", tool, ref)
            raise _err("position_not_shared")
        size = len(text.encode())
        if size > settings.max_response_bytes:
            log.info("tool=%s subject=%s error=response_too_large bytes=%d", tool, ref, size)
            raise _err("limit_exceeded", {"max": settings.max_response_bytes})
        log.info("tool=%s subject=%s ok bytes=%d", tool, ref, size)
        return result

    read = backends.read
    read_auth = require_scopes(SCOPE_READ)

    @mcp.tool(annotations=READ_ONLY)
    async def get_my_access() -> dict:
        """Show which account this connection is signed in as and what it may access.
        Use it when other tools return 'not permitted' or 'not found'."""
        p = await _principal()
        return {"subject": p.subject, "roles": sorted(p.roles), "vehicle_count": len(p.vehicle_ids),
                "granted": bool(p.roles and p.vehicle_ids)}

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def list_vehicles() -> dict:
        """List the vehicles this account may read (id, display name, last received time)."""
        return await _call("list_vehicles", "reader", read.list_vehicles, None)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def get_vehicle_status(
        vehicle_id: str,
        parameter_ids: Annotated[list[str], Field(max_length=80, description="empty = all recently observed")] = [],  # noqa: B006
        window_seconds: Annotated[int, Field(ge=1, le=3600)] = 60,
        include_synthetic: bool = False,
        stale_after_seconds: Annotated[float, Field(gt=0, le=86400)] = 10.0,
    ) -> dict:
        """Latest value of several parameters at once plus short-window min/max/mean and freshness.
        Use while driving for 'what is it now'. Latest values of different parameters may come from
        different observations (compare record_id)."""
        return await _call("get_vehicle_status", "reader", read.get_vehicle_status, vehicle_id,
                           parameter_ids=list(parameter_ids), window_seconds=window_seconds,
                           include_synthetic=include_synthetic, stale_after_seconds=stale_after_seconds)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def list_parameters(vehicle_id: str, sensor_kind: Literal["ecu", "gnss", "imu"] | None = None,
                              include_synthetic: bool = False) -> dict:
        """List parameters known for a vehicle with unit(s), sensor kind and last capture time."""
        return await _call("list_parameters", "reader", read.list_parameters, vehicle_id,
                           sensor_kind=sensor_kind, include_synthetic=include_synthetic)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def list_measurement_runs(
        vehicle_id: str,
        from_: Annotated[str | None, Field(alias="from")] = None,
        to: str | None = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        cursor: str | None = None,
        include_synthetic: bool = False,
    ) -> dict:
        """List measurement runs (time range, observation count, segments) newest first, paged by cursor."""
        kwargs: dict[str, Any] = {"limit": limit, "cursor": cursor, "include_synthetic": include_synthetic}
        if from_ is not None:
            kwargs["from"] = from_
        if to is not None:
            kwargs["to"] = to
        return await _call("list_measurement_runs", "reader", read.list_measurement_runs, vehicle_id, **kwargs)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def query_telemetry(
        vehicle_id: str,
        select: Select,
        scope: Scope | None = None,
        filters: Filters | None = None,
        include_synthetic: bool = False,
        order: Order | None = None,
        limit: Annotated[int, Field(ge=1, le=5000)] = 1000,
        cursor: str | None = None,
        where: dict | None = None,
        anchor: dict | None = None,
    ) -> dict:
        """Raw observations (one row per acquisition) for chosen parameters, with unit, provenance and
        missing reasons, for a short time range: a whole drive needs hundreds of pages, so use get_drive_report
        or find_moments for that. Page with next_cursor to reach all data; nothing is down-sampled.
        'where' and 'anchor' are not supported in this version."""
        return await _call("query_telemetry", "reader", read.query_telemetry, vehicle_id,
                           select=_dump(select), scope=_dump(scope), filters=_dump(filters),
                           include_synthetic=include_synthetic, order=_dump(order), limit=limit,
                           cursor=cursor, where=where, anchor=anchor)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def get_telemetry_stats(
        vehicle_id: str,
        select: Select,
        scope: Scope | None = None,
        filters: Filters | None = None,
        include_synthetic: bool = False,
        where: dict | None = None,
        anchor: dict | None = None,
    ) -> dict:
        """count/min/max/mean per parameter over a scope, grouped by unit (never mixes units)."""
        return await _call("get_telemetry_stats", "reader", read.get_telemetry_stats, vehicle_id,
                           select=_dump(select), scope=_dump(scope), filters=_dump(filters),
                           include_synthetic=include_synthetic, where=where, anchor=anchor)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def check_drive(
        vehicle_id: str,
        run_id: Annotated[str | None, Field(description="omit for the newest run")] = None,
        include_synthetic: bool = False,
    ) -> dict:
        """What looked wrong in one recorded drive, decided by fixed rules on the server (the same result as
        the check screen of the Web Console): findings (with time and the usual range), every check
        with its range and result, what could not be judged and why, and readings that were wrong
        because the ECU reply was not read correctly (a recording problem, not a car problem)."""
        return await _call("check_drive", "reader", read.check_drive, vehicle_id, run_id=run_id,
                           include_synthetic=include_synthetic)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def get_drive_report(
        vehicle_id: str,
        run_ids: Annotated[list[str], Field(max_length=50, description="omit for the newest run")] = [],  # noqa: B006
        from_: Annotated[str | None, Field(alias="from", description=(
            "ISO 8601 start; from/to instead of run_ids covers all runs in the range, at most 92 days"))] = None,
        to: str | None = None,
        parameter_ids: Annotated[list[str], Field(max_length=80, description="empty = everything measured")] = [],  # noqa: B006
        points: Annotated[int, Field(ge=0, le=200, description="time steps over all runs; 0 = totals only")] = 40,
        include_synthetic: bool = False,
    ) -> dict:
        """START HERE to analyse recorded drives: one call summarizes whole runs. Returns which items were
        measured when, and for every item count/min/max/mean plus its course over time (mean/min/max per
        slice; slices[i] gives the time of position i). Then use find_moments for what stands out."""
        kwargs: dict[str, Any] = {"run_ids": list(run_ids), "to": to, "parameter_ids": list(parameter_ids),
                                  "points": points, "include_synthetic": include_synthetic}
        if from_ is not None:
            kwargs["from"] = from_
        return await _call("get_drive_report", "reader", read.get_drive_report, vehicle_id, **kwargs)

    @mcp.tool(auth=read_auth, annotations=READ_ONLY)
    async def find_moments(
        vehicle_id: str,
        conditions: Annotated[list[Condition], Field(min_length=1, max_length=4, description=(
            "all must hold in the same observation, e.g. knock correction < 0"))],
        context_parameter_ids: Annotated[list[str], Field(max_length=30, description=(
            "other items to report for each moment, e.g. engine speed, load, A/F"))] = [],  # noqa: B006
        run_ids: Annotated[list[str], Field(max_length=50, description="omit for the newest run")] = [],  # noqa: B006
        from_: Annotated[str | None, Field(alias="from", description="ISO 8601 start; may be combined with run_ids")] = None,
        to: str | None = None,
        around_seconds: Annotated[float, Field(ge=0, le=10, description="also cover this long before and after")] = 1.0,
        merge_gap_seconds: Annotated[float, Field(gt=0, le=60, description="matches closer than this are one moment")] = 2.0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        include_synthetic: bool = False,
    ) -> dict:
        """Find when something happened in recorded drives and what the other items were at that time
        (min/max/mean per moment), without reading raw rows. When truncated, repeat with the same
        run_ids and from=next_from, or tighten the conditions."""
        kwargs: dict[str, Any] = {
            "conditions": [x.model_dump() for x in conditions], "run_ids": list(run_ids), "to": to,
            "context_parameter_ids": list(context_parameter_ids), "around_seconds": around_seconds,
            "merge_gap_seconds": merge_gap_seconds, "limit": limit, "include_synthetic": include_synthetic}
        if from_ is not None:
            kwargs["from"] = from_
        return await _call("find_moments", "reader", read.find_moments, vehicle_id, **kwargs)

    plan = backends.plan
    if plan is not None:
        @mcp.tool(auth=read_auth, annotations=READ_ONLY)
        async def list_plannable_parameters(
                vehicle_id: str, sensor_kind: Literal["ecu", "gnss", "imu"] | None = None) -> dict:
            """Parameters that may be put into a measurement plan, with verification state and limits."""
            return await _call("list_plannable_parameters", "reader", plan.list_plannable_parameters,
                               vehicle_id, sensor_kind=sensor_kind)

        @mcp.tool(auth=require_scopes(SCOPE_READ, SCOPE_PLAN),
                  annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                              idempotentHint=False, openWorldHint=False))
        async def submit_plan_draft(
            vehicle_id: str,
            purpose: Annotated[str, Field(min_length=1, max_length=500)],
            parameters: Annotated[list[PlanParameter], Field(min_length=1, max_length=80)],
            base_plan_revision_id: str | None = None,
            expires_in_seconds: Annotated[int, Field(ge=60, le=30 * 86400)] = 86400,
        ) -> dict:
            """Save a measurement plan DRAFT for later review. It is not approved, sent or applied to
            the vehicle by this call. To change the measurement now, use apply_measurement_plan."""
            return await _call("submit_plan_draft", "planner", plan.create_plan_draft, vehicle_id,
                               purpose=purpose, parameters=[p.model_dump() for p in parameters],
                               base_plan_revision_id=base_plan_revision_id,
                               expires_in_seconds=expires_in_seconds)

        @mcp.tool(auth=require_scopes(SCOPE_READ, SCOPE_PLAN),
                  annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                              idempotentHint=False, openWorldHint=False))
        async def apply_measurement_plan(
            vehicle_id: str,
            purpose: Annotated[str, Field(min_length=1, max_length=500, description="what the user wants to find out")],
            parameters: Annotated[list[PlanParameter], Field(
                min_length=1, max_length=80,
                description="the COMPLETE new set of items (it replaces the current one), at most 64 ECU items "
                            "(old app versions: 20). Omit rate_hz unless "
                            "the user asked for a rate: ECU items are then read as fast as the device can "
                            "(old app versions: 5 Hz). EVERY ECU item slows down all of them, so "
                            "choose only what the question needs. All items of one "
                            "sensor kind share one rate, so a rate on one ECU item applies to all of them")],
            device_id: Annotated[str | None, Field(description="only when several devices are permitted")] = None,
            expires_in_seconds: Annotated[int | None, Field(
                ge=60, le=86400, description="how long the device may still fetch this change. Usually omit it: "
                                             "15 minutes while the vehicle is being measured, otherwise 24 hours "
                                             "so that the change waits for the next recording")] = None,
        ) -> dict:
            """Change what the vehicle's logger measures: checks that the items and rates are possible,
            then queues the change for the permitted device in this one call (no approval step).
            REPLACES the current set of measured items; recorded data is kept. Reading only: nothing is
            written to the ECU. Item ids come from list_plannable_parameters. accepted=true means waiting
            for the device, not applied: follow it with get_plan_status. waiting_for_recording=true means the
            vehicle is not being measured now and the change is applied when the next recording receives ECU
            values; it does not start one (start_recording does). rate_hz null in the answer means that
            the device decides the rate; the rate really reached is known only from recorded data.
            accepted=false means nothing was changed; see reason, problems and suggestions."""
            return await _call("apply_measurement_plan", "planner", plan.request_measurement_change, vehicle_id,
                               purpose=purpose, parameters=[p.model_dump() for p in parameters],
                               device_id=device_id, expires_in_seconds=expires_in_seconds)

        @mcp.tool(auth=read_auth, annotations=READ_ONLY)
        async def get_plan_status(vehicle_id: str, plan_revision_id: str) -> dict:
            """Result of a requested change. 'outcome' is the summary: waiting_for_device,
            waiting_for_recording (kept until the vehicle is being measured or expires_at passes),
            fetched_by_device, applying, applied_not_observed, observed (the Server received every
            planned item afterwards), observed_synthetic (test data), failed, rejected, expired,
            cancelled or unknown. 'state' only says whether the plan may still be delivered."""
            return await _call("get_plan_status", "reader", plan.get_plan_status, vehicle_id,
                               plan_revision_id=plan_revision_id)

    display = backends.display
    if display is not None:
        @mcp.tool(auth=require_scopes(SCOPE_READ, SCOPE_PLAN),
                  annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                              idempotentHint=False, openWorldHint=False))
        async def apply_display_preset(
            vehicle_id: str,
            preset_id: Annotated[Literal["standard", "engine", "driving", "logger", "monitor"] | None, Field(
                description="a built-in display. Give this OR widgets. monitor (boost, A/F, knock correction, IAM, "
                            "ignition timing, intake air temperature) needs app 0.1.0-rc.4 or later; older apps reject it")] = None,
            widgets: Annotated[list[DisplayWidget] | None, Field(
                min_length=1, max_length=12,
                description="the items to show, in order. Usually parameterId alone is enough; items the app "
                            "has no default look for also need min and max")] = None,
            name: Annotated[str | None, Field(max_length=40, description="short title, only with widgets")] = None,
            after_plan_revision_id: Annotated[str | None, Field(
                description="plan_revision_id from apply_measurement_plan: show this display only after that "
                            "measurement change succeeded. Omit to change the display on its own")] = None,
            device_id: Annotated[str | None, Field(description="only when several devices are permitted")] = None,
            expires_in_seconds: Annotated[int | None, Field(
                ge=60, le=86400, description="how long the device may still switch. Omit for 1 hour, or with "
                                             "after_plan_revision_id as long as that change may wait")] = None,
        ) -> dict:
            """Change which items the phone in the car SHOWS and how. It never changes what is measured:
            an item that is not measured is shown as 'not acquired' (to measure it, call
            apply_measurement_plan first). Replaces an earlier display request that is still open.
            accepted=true means queued, not shown: the device switches when it next checks in, also while
            driving and without any touch; older app versions wait until the vehicle is stopped.
            Follow it with get_display_status. accepted=false means nothing was changed; see reason and problems."""
            return await _call("apply_display_preset", "planner", display.request_display_change, vehicle_id,
                               preset_id=preset_id, name=name, device_id=device_id,
                               widgets=None if widgets is None else [_dump(w) for w in widgets],
                               after_plan_revision_id=after_plan_revision_id,
                               expires_in_seconds=expires_in_seconds)

        @mcp.tool(auth=read_auth, annotations=READ_ONLY)
        async def get_display_status(vehicle_id: str, display_request_id: Annotated[
                str | None, Field(description="omit for the newest request")] = None) -> dict:
            """Result of a display change. 'outcome': waiting_for_measurement, waiting_for_device,
            fetched_by_device, held (only older app versions: waiting until the vehicle is stopped),
            applied (the device reports it is shown), rejected, failed, expired, superseded or cancelled; 'reason' says why.
            Unless it is applied, the previous display stays. last_reported_display is what the device last
            said it shows."""
            return await _call("get_display_status", "reader", display.get_display_status, vehicle_id,
                               display_request_id=display_request_id)

    recording = backends.recording
    if recording is not None:
        @mcp.tool(auth=require_scopes(SCOPE_READ, SCOPE_PLAN),
                  annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                              idempotentHint=True, openWorldHint=False))
        async def start_recording(
            vehicle_id: str,
            device_id: Annotated[str | None, Field(description="only when several devices are permitted")] = None,
            expires_in_seconds: Annotated[int, Field(
                ge=30, le=600, description="how long the device may still start; later it must be asked again")] = 120,
        ) -> dict:
            """Ask the phone in the car to start recording. Call it ONLY when the user asks for it now, never on
            your own judgement or because of an earlier conversation: it also starts again after the user
            stopped the recording by hand. Reading only: nothing is written to the ECU. accepted=true means
            requested, not started: follow it with get_recording_status. It does not change the measured
            items. There is no tool to stop the recording. accepted=false means nothing was requested; see reason."""
            return await _call("start_recording", "planner", recording.request_recording_start, vehicle_id,
                               device_id=device_id, expires_in_seconds=expires_in_seconds)

        @mcp.tool(auth=read_auth, annotations=READ_ONLY)
        async def get_recording_status(vehicle_id: str, recording_request_id: Annotated[
                str | None, Field(description="omit for the newest request")] = None) -> dict:
            """Result of start_recording and whether the vehicle records now. request.outcome:
            waiting_for_device, fetched_by_device, waiting_for_ecu (the device keeps trying until expires_at;
            is the ignition on?), started (the device reports ECU values; data_received=true once they reached
            the Server), rejected, failed or expired; 'reason' says why. expired with fetched_at null: the
            device never fetched it (out of coverage, app not waiting, or an app version without this
            function). device.recording_state is what the device last said about itself: recording,
            stopped_by_user, waiting_for_ecu, stopped, error, or unknown when received_at is over 2 minutes ago."""
            return await _call("get_recording_status", "reader", recording.get_recording_status, vehicle_id,
                               recording_request_id=recording_request_id)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        try:
            await anyio.to_thread.run_sync(grants.ping)
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok", "backend": "mock" if backends.synthetic_only else "product"})

    return mcp


def build_from_settings(settings: Settings):
    from . import backends as backends_mod
    from .auth import build_auth
    from .authz import PgGrantStore, StaticGrantStore

    if settings.backend == "product":
        # Same fail-closed start as the product API: never serve a schema this build does not know.
        from product_v1 import store
        store.require_schema()
    grants = (StaticGrantStore(settings.static_grants_json) if settings.grants == "static"
              else PgGrantStore(settings.database_url))
    return build_server(settings, backends_mod.load(settings.backend), grants, build_auth(settings))


def http_app(settings: Settings):
    mcp = build_from_settings(settings)
    return mcp.http_app(path=settings.path, stateless_http=True, json_response=True)
