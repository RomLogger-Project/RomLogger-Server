"""Logger definition routes. Contract: docs/interfaces/logger_definition_delivery_v1.md §4.1.

The content goes in, never out: no route here returns it.
"""
from __future__ import annotations

import base64
import binascii
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from ... import logger_definition as definitions
from ...principal import Principal
from ..auth import require_manager
from ..errors import AdminHTTPError, bad_request, conflict, not_found
from .common import Body, audited, deny, visible_vehicle

router = APIRouter(prefix="/admin/v1/vehicles/{vehicle_id}/logger-definition",
                   dependencies=[Depends(require_manager)])
MAX_BODY = 12 * 1024 * 1024            # 8 MiB as base64 plus the JSON around it


class RegisterBody(Body):
    file_label: str
    content_base64: str


class RemoveBody(Body):
    confirm_sha256: str


def _http(exc: definitions.DefinitionError) -> AdminHTTPError:
    if exc.code == "not_found":
        return AdminHTTPError(404, "not_found", exc.message)
    if exc.code == "conflict":
        return conflict(exc.message)
    return AdminHTTPError(422, exc.code, exc.message)


async def _read(request: Request) -> bytes:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise AdminHTTPError(413, "too_large", "ファイルが大きすぎます（上限 8 MiB）")
    return bytes(raw)


def _register(p: Principal, vehicle_id: UUID, raw: bytes) -> dict:
    try:
        visible_vehicle(p, vehicle_id)
        try:
            body = RegisterBody.model_validate_json(raw)
            content = base64.b64decode(body.content_base64, validate=True)
        except (ValidationError, binascii.Error, ValueError):
            raise bad_request("file_label と content_base64 が必要です") from None
        result = definitions.register(vehicle_id, body.file_label, content)
    except AdminHTTPError as exc:
        raise deny(p, "logger_definition.register", "vehicle", vehicle_id, exc) from None
    except definitions.DefinitionError as exc:
        raise deny(p, "logger_definition.register", "vehicle", vehicle_id, _http(exc)) from None
    audited(p, "logger_definition.register", "logger_definition", result["definition_id"], "ok")
    return result


@router.post("", status_code=201)
async def register(vehicle_id: UUID, request: Request, response: Response,
                   p: Principal = Depends(require_manager)):
    result = await run_in_threadpool(_register, p, vehicle_id, await _read(request))
    if result["status"] == "already_registered":
        response.status_code = 200
    return result


@router.get("")
def show(vehicle_id: UUID, p: Principal = Depends(require_manager)):
    visible_vehicle(p, vehicle_id)
    try:
        return definitions.overview(vehicle_id)
    except definitions.DefinitionError as exc:
        raise _http(exc) from None


@router.post("/remove")
def remove(vehicle_id: UUID, body: RemoveBody, p: Principal = Depends(require_manager)):
    try:
        visible_vehicle(p, vehicle_id)
        result = definitions.remove(vehicle_id, body.confirm_sha256)
    except AdminHTTPError as exc:
        raise deny(p, "logger_definition.remove", "vehicle", vehicle_id, exc) from None
    except definitions.DefinitionError as exc:
        raise deny(p, "logger_definition.remove", "vehicle", vehicle_id, _http(exc)) from None
    audited(p, "logger_definition.remove", "logger_definition", result["definition_id"], "ok")
    return result
