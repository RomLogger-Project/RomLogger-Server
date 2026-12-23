"""Isolated product-v1 FastAPI application. Existing PoC endpoints are untouched."""
from contextlib import asynccontextmanager
from datetime import datetime
from math import isfinite
from typing import Annotated, Literal
from uuid import UUID, uuid4
import gzip
import hashlib
import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from psycopg.errors import IntegrityError
from psycopg import OperationalError

from . import store, commands, enrollment, logger_definition
from .display import delivery as display_delivery
from .recording import delivery as recording_delivery
from .request_encoding import GzipRequestMiddleware


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def check_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must include timezone")
    return value


class ProfileParameter(StrictModel):
    parameter_id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=256)
    unit: str = Field(max_length=32)


class ProfileRevision(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    profile_revision_id: UUID
    logger_definition_fingerprint: str = Field(min_length=1, max_length=256)
    parameters: list[ProfileParameter] = Field(min_length=1, max_length=200)
    # #68 optional, backward compatible. Omitted == "ecu" (legacy Agent profiles).
    sensor_kind: Literal["ecu", "gnss", "imu"] | None = None


class CapabilityParameter(StrictModel):
    parameter_id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=256)
    unit: str = Field(max_length=64)
    availability: Literal["defined", "possibly_supported", "verified_readable",
                          "unsupported", "unknown"]
    evidence: str | None = Field(default=None, max_length=512)


class CapabilitySnapshot(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    logger_version: str = Field(min_length=1, max_length=120)
    definition_fingerprint: str = Field(min_length=1, max_length=256)
    ecu_identity: str | None = Field(default=None, max_length=256)
    observed_at: datetime
    parameters: list[CapabilityParameter] = Field(max_length=1000)

    @field_validator("observed_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)


class MeasurementValue(StrictModel):
    parameter_id: str = Field(min_length=1, max_length=120)
    value: float

    @field_validator("value", mode="before")
    @classmethod
    def valid_number(cls, value):
        if type(value) not in (int, float) or not isfinite(value):
            raise ValueError("value must be a finite JSON number")
        return value


class RecordCommon(StrictModel):
    record_id: UUID
    captured_at: datetime
    source_kind: Literal["ecu", "synthetic", "agent", "device_sensor"]  # narrowed per kind
    segment_id: UUID | None = None

    @field_validator("captured_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)


class Observation(RecordCommon):
    kind: Literal["observation"]
    segment_id: UUID
    # device_sensor = real Android GNSS/IMU; allowed only for gnss/imu profiles.
    source_kind: Literal["ecu", "synthetic", "device_sensor"]
    sequence: int = Field(ge=0)
    profile_revision_id: UUID
    values: list[MeasurementValue] = Field(min_length=1, max_length=200)


class Event(RecordCommon):
    kind: Literal["event"]
    source_kind: Literal["ecu", "synthetic", "agent"]
    event_type: str = Field(min_length=1, max_length=120)
    data: dict


class Gap(RecordCommon):
    kind: Literal["gap"]
    source_kind: Literal["ecu", "synthetic", "agent"]
    event_type: str = Field(min_length=1, max_length=120)
    data: dict


class Batch(StrictModel):
    protocol_version: Literal[1]
    batch_id: UUID
    device_id: UUID
    vehicle_id: UUID
    run_id: UUID
    records: list[Annotated[Observation | Event | Gap, Field(discriminator="kind")]] = Field(
        min_length=1, max_length=128
    )


class CommandClaimRequest(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    current_plan_revision_id: UUID | None = None
    # #146 optional: the measurement plan the device has ACTUALLY applied.
    # Absent (legacy) != explicit null (no plan applied); see commands.claim.
    applied_plan_revision_id: UUID | None = None
    client_state_revision: str = Field(min_length=1,max_length=128)


class CommandReportRequest(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    command_id: UUID
    report_id: UUID
    state: Literal["received","rejected","applying","applied_unverified",
                   "verified","failed","expired","cancelled","unknown"]
    observed_profile_revision_id: UUID | None = None
    # #145 optional: one registered profile revision per sensor_kind (ECU/GNSS/IMU).
    observed_profile_revision_ids: list[UUID] | None = Field(default=None,min_length=1,
                                                             max_length=3)
    result_reason: str | None = Field(default=None,max_length=1024)
    reported_at: datetime

    @field_validator("reported_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)


class DisplayClaimRequest(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID


class LoggerDefinitionCheck(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID


class DisplayReportRequest(StrictModel):
    # Contract display_delivery_v1 §2.2.
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    display_request_id: UUID
    report_id: UUID
    state: Literal["held","applied","rejected","failed","expired"]
    result_reason: str | None = Field(default=None,pattern=r"^[a-z0-9_.:-]{1,128}$")
    displayed_preset_id: str | None = Field(default=None,pattern=r"^[a-z0-9_.-]{1,64}$")
    displayed_preset_version: int | None = Field(default=None,ge=1,le=2**31-1)
    reported_at: datetime

    @field_validator("reported_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)

    @model_validator(mode="after")
    def complete(self):
        if self.state == "applied":
            if self.displayed_preset_id is None or self.displayed_preset_version is None:
                raise ValueError("applied must name the displayed preset")
        elif self.result_reason is None:
            raise ValueError("result_reason is required")
        return self


class RecordingClaimRequest(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID


class RecordingReportRequest(StrictModel):
    # Contract recording_start_v1 §2.3.
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    recording_request_id: UUID
    report_id: UUID
    state: Literal["waiting_ecu","started","rejected","failed","expired"]
    result_reason: str | None = Field(default=None,pattern=r"^[a-z0-9_.:-]{1,128}$")
    run_id: UUID | None = None
    reported_at: datetime

    @field_validator("reported_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)

    @model_validator(mode="after")
    def complete(self):
        if self.state == "started" and self.run_id is None:
            raise ValueError("started must name the run")
        if self.state in ("rejected","failed","expired") and self.result_reason is None:
            raise ValueError("result_reason is required")
        return self


class ReconcileRequest(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    reported_at: datetime
    client_state_revision: str = Field(min_length=1,max_length=128)
    current_run_id: UUID | None = None
    observed_profile_revision_id: UUID | None = None
    last_command_id: UUID | None = None
    local_execution_records: list[dict] = Field(default_factory=list,max_length=64)

    @field_validator("reported_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)


class Acquisition(StrictModel):
    last_observed_at: datetime | None
    recent_hz: float | None = Field(ge=0, allow_inf_nan=False)
    drop_count: int = Field(ge=0)

    @field_validator("last_observed_at")
    @classmethod
    def last_time_aware(cls, value):
        return check_aware(value) if value is not None else None


class Spool(StrictModel):
    unacked_records: int = Field(ge=0)
    pending_bytes: int = Field(ge=0)


class DeviceStatus(StrictModel):
    protocol_version: Literal[1]
    device_id: UUID
    vehicle_id: UUID
    reported_at: datetime
    agent_version: str = Field(min_length=1, max_length=128)
    logger_state: Literal["not_started", "starting", "logging", "stopped", "error", "unknown"]
    # Why it is not recording ECU values: stopped_by_user, waiting_for_ecu (recording_start_v1 §4).
    logger_state_reason: str | None = Field(default=None,pattern=r"^[a-z0-9_]{1,64}$")
    acquisition: Acquisition
    spool: Spool
    run_id: UUID | None = None
    segment_id: UUID | None = None
    profile_revision_id: UUID | None = None
    ecu_state: str | None = Field(default=None,max_length=256)
    link_error_count: int | None = Field(default=None,ge=0)

    @field_validator("reported_at")
    @classmethod
    def aware(cls, value):
        return check_aware(value)


class EnrollmentExchange(StrictModel):
    # Contract device_enrollment_v1 §2: exactly 8 ASCII digits as a string.
    code: str = Field(pattern=r"^[0-9]{8}$", min_length=8, max_length=8)

    @field_validator("code", mode="before")
    @classmethod
    def string_only(cls, value):
        if not isinstance(value, str):
            raise ValueError("code must be a string")
        return value


ENROLLMENT_PATH = "/api/agent/v1/enrollment/exchange"
BATCH_PATH = "/api/agent/v1/telemetry/batches"
# Applies to the JSON itself; for a gzip request, before and after decoding (#148).
MAX_BATCH_BYTES = 512 * 1024


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.require_schema()
    yield


app = FastAPI(title="RomLogger Product Agent API v1", lifespan=lifespan)


def fail(status: int, code: str, message: str, details=None):
    return HTTPException(status, detail={"error": {"code": code, "message": message,
                                                    "retryable": status >= 500,
                                                    "details": details or {}}})


def require_device(authorization: str | None = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise fail(401, "UNAUTHORIZED", "Device authentication required")
    secret = authorization[7:]
    if not secret or len(secret) > 512:
        raise fail(401, "UNAUTHORIZED", "Invalid device token")
    fingerprint = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    with store.connect() as db:
        row = db.execute("""SELECT device_id,vehicle_id,token_sha256 FROM v1_devices
                 WHERE token_sha256=%s AND revoked_at IS NULL""", (fingerprint,)).fetchone()
    if not row or not secrets.compare_digest(row["token_sha256"], fingerprint):
        raise fail(401, "UNAUTHORIZED", "Invalid device credentials")
    return row


def error_response(request: Request, status: int, code: str, message: str,
                   retryable: bool = False, details=None, headers=None):
    return JSONResponse(status_code=status, headers=headers, content={
        "request_id": getattr(request.state, "request_id", str(uuid4())),
        "error": {"code": code, "message": message, "retryable": retryable,
                  "details": details or {}}})


@app.middleware("http")
async def request_guard(request: Request, call_next):
    request.state.request_id = str(uuid4())
    path = request.url.path
    if path == ENROLLMENT_PATH:
        # Checked before body parsing so an http:// or disabled call never reaches
        # validation. Every enrollment response is marked no-store.
        response = await enrollment_guard(request, call_next)
        response.headers["Cache-Control"] = "no-store"
        return response
    max_bytes = (
        MAX_BATCH_BYTES if path == BATCH_PATH
        else 64 * 1024 if path == "/api/agent/v1/reconcile"
        else 16 * 1024 if path.startswith(("/api/agent/v1/commands/", "/api/agent/v1/display/",
                                                "/api/agent/v1/recording/",
                                         "/api/agent/v1/logger-definition/"))
        else None
    )
    if max_bytes is not None:
        # A bounded body check is required even when Content-Length is omitted.
        size = request.headers.get("content-length")
        if size is not None:
            try:
                if int(size) > max_bytes:
                    return error_response(request, 413, "PAYLOAD_TOO_LARGE",
                                          "Maximum batch body size exceeded")
            except ValueError:
                return error_response(request, 400, "BAD_CONTENT_LENGTH",
                                      "Invalid Content-Length header")
        if len(await request.body()) > max_bytes:
            return error_response(request, 413, "PAYLOAD_TOO_LARGE",
                                  "Maximum batch body size exceeded")
    return await call_next(request)


# Added after request_guard, so it runs first and the guard sees the decoded body.
app.add_middleware(GzipRequestMiddleware, path=BATCH_PATH, max_bytes=MAX_BATCH_BYTES,
                   error_response=error_response)


async def enrollment_guard(request: Request, call_next):
    source, forwarded_https = enrollment.client_context(
        request.client.host if request.client else None, request.headers)
    request.state.enrollment_source = source
    if not (request.url.scheme == "https" or forwarded_https
            or enrollment.allow_insecure_http()):
        return error_response(request, 403, "HTTPS_REQUIRED",
                              "Device enrollment requires HTTPS")
    if not enrollment.enabled():
        err = enrollment.unavailable()
        return error_response(request, err.status, err.code, err.message)
    max_bytes = 1024
    size = request.headers.get("content-length")
    if size is not None:
        try:
            if int(size) > max_bytes:
                return error_response(request, 413, "PAYLOAD_TOO_LARGE",
                                      "Maximum enrollment body size exceeded")
        except ValueError:
            return error_response(request, 400, "BAD_CONTENT_LENGTH",
                                  "Invalid Content-Length header")
    if len(await request.body()) > max_bytes:
        return error_response(request, 413, "PAYLOAD_TOO_LARGE",
                              "Maximum enrollment body size exceeded")
    return await call_next(request)


@app.exception_handler(enrollment.EnrollmentError)
async def enrollment_error_handler(request: Request, exc: enrollment.EnrollmentError):
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return error_response(request, exc.status, exc.code, exc.message,
                          retryable=exc.retryable, headers=headers)


@app.exception_handler(store.DomainError)
async def domain_error_handler(request: Request, exc: store.DomainError):
    return error_response(request, exc.status, exc.code, exc.message,
                          details=exc.details)


@app.exception_handler(OperationalError)
async def storage_unavailable_handler(request: Request, exc: OperationalError):
    # Connection loss can happen BEFORE commit or AFTER commit but BEFORE ACK.
    # The Agent must keep the batch and retry with unchanged record IDs.
    # Never expose the DSN, server credentials or driver exception text.
    return error_response(request, 503, "STORAGE_UNAVAILABLE",
                          "Storage confirmation unavailable; retain unacknowledged data",
                          retryable=True)


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    # A concurrent duplicate/constraint failure is never an ACK.
    return error_response(request, 409, "DATABASE_CONSTRAINT_CONFLICT",
                          "Conflicting record")


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
        e = detail["error"]
        return error_response(request, exc.status_code, e["code"], e["message"],
                              retryable=e.get("retryable", False),
                              details=e.get("details"))
    return error_response(request, exc.status_code, "HTTP_ERROR",
                          "The operation was rejected")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    # Do not echo raw user-supplied input, Authorization or stack traces.
    issues = [{"loc": [str(p) for p in e.get("loc", ())],
               "type": e.get("type", "invalid")} for e in exc.errors()]
    if any(e.get("loc") == ("body", "protocol_version") and
           e.get("type") == "literal_error" for e in exc.errors()):
        # Contract v1 distinguishes an unsupported major version (426)
        # from other invalid fields (422). No partial processing has occurred.
        return error_response(request, 426, "UNSUPPORTED_PROTOCOL_VERSION",
                              "Unsupported Agent API protocol version")
    return error_response(request, 422, "INVALID_REQUEST",
                          "Request does not match the v1 schema",
                          details={"issues": issues})


@app.get("/health")
def health():
    return {"ok": True, "service": "RomLogger-product-v1"}


@app.post(ENROLLMENT_PATH, status_code=201)
def enrollment_exchange(body: EnrollmentExchange, request: Request):
    """Anonymous one-time pairing code exchange (contract device_enrollment_v1).

    No Authorization: the code is the credential. Vehicle binding is server-side."""
    return enrollment.exchange(body.code, request.state.enrollment_source)


@app.put("/api/agent/v1/profile-revisions/{profile_revision_id}")
def put_profile(profile_revision_id: UUID, request: ProfileRevision, response: Response,
                device=Depends(require_device)):
    if profile_revision_id != request.profile_revision_id:
        raise fail(422, "PROFILE_ID_MISMATCH", "URL and body profile IDs differ")
    # exclude_none keeps legacy profiles (no sensor_kind) byte-identical in hash.
    result = store.register_profile(device,request.model_dump(mode="json",exclude_none=True))
    response.status_code = 201 if result["status"] == "registered" else 200
    return result


@app.put("/api/agent/v1/capability-snapshots/{snapshot_id}")
def put_capability(snapshot_id: UUID, request: CapabilitySnapshot, response: Response,
                   device=Depends(require_device)):
    result = store.register_capability(device,str(snapshot_id),
                                       request.model_dump(mode="json",exclude_none=True))
    response.status_code = 201 if result["status"] == "registered" else 200
    return result


@app.post(BATCH_PATH)
def post_batch(request: Batch, device=Depends(require_device)):
    return store.ingest_batch(device,request.model_dump(mode="json",exclude_none=True))


@app.post("/api/agent/v1/status")
def post_status(request: DeviceStatus, device=Depends(require_device)):
    return store.update_status(device,request.model_dump(mode="json",exclude_none=True))


@app.get("/api/agent/v1/telemetry/recent")
def recent(limit: int = Query(100, ge=1, le=500), device=Depends(require_device)):
    """Temporary authenticated readback for the Server-first phase, NOT public MCP."""
    return store.recent_records(device,limit)

@app.post("/api/agent/v1/reconcile")
def agent_reconcile(request: ReconcileRequest, device=Depends(require_device)):
    return commands.reconcile(device,request.model_dump(mode="json",exclude_none=True))


@app.post("/api/agent/v1/commands/claim")
def agent_claim(request: CommandClaimRequest, device=Depends(require_device)):
    # exclude_unset (not exclude_none): an explicit null applied_plan_revision_id
    # must stay distinguishable from a legacy client that never sends the key.
    return commands.claim(device,request.model_dump(mode="json",exclude_unset=True))


@app.post("/api/agent/v1/commands/{command_id}/report")
def agent_report(command_id: UUID, request: CommandReportRequest,
                 device=Depends(require_device)):
    return commands.report(device,command_id,request.model_dump(mode="json",exclude_none=True))


@app.post("/api/agent/v1/recording/claim")
def agent_recording_claim(request: RecordingClaimRequest, device=Depends(require_device)):
    return recording_delivery.claim(device,request.model_dump(mode="json"))


@app.post("/api/agent/v1/recording/{recording_request_id}/reports")
def agent_recording_report(recording_request_id: UUID, request: RecordingReportRequest,
                           device=Depends(require_device)):
    return recording_delivery.report(device,recording_request_id,
                                     request.model_dump(mode="json",exclude_none=True))


@app.post("/api/agent/v1/display/claim")
def agent_display_claim(request: DisplayClaimRequest, device=Depends(require_device)):
    return display_delivery.claim(device,request.model_dump(mode="json"))


@app.post("/api/agent/v1/display/{display_request_id}/reports")
def agent_display_report(display_request_id: UUID, request: DisplayReportRequest,
                         device=Depends(require_device)):
    return display_delivery.report(device,display_request_id,
                                   request.model_dump(mode="json",exclude_none=True))


@app.post("/api/agent/v1/logger-definition/check")
def agent_logger_definition_check(request: LoggerDefinitionCheck, response: Response,
                                  device=Depends(require_device)):
    response.headers["Cache-Control"] = "private, no-store"
    return logger_definition.check(device,request.model_dump(mode="json"))


@app.get("/api/agent/v1/logger-definition/{sha256}/content")
def agent_logger_definition_content(sha256: str, request: Request,
                                    device=Depends(require_device)):
    """The registered bytes, unchanged (contract logger_definition_delivery_v1 §2.2)."""
    content = logger_definition.fetch(device,sha256)
    headers = {"Cache-Control": "private, no-store", "Vary": "Accept-Encoding"}
    accepted = {part.strip().lower() for part in
                request.headers.get("accept-encoding", "").split(",")}
    if "gzip" in accepted:
        content = gzip.compress(content, compresslevel=6)
        headers["Content-Encoding"] = "gzip"
    return Response(content, media_type="application/xml", headers=headers)
