"""Management API application factory.

Routers register themselves in ROUTERS (one line each). Every router must depend on
``auth.require_owner`` or ``auth.require_manager``; ``create_app`` checks that at startup.
"""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .. import enrollment, store
from .auth import CLIENT_HEADER, AdminSettings, AdminPrincipal, Verifier, require_manager, subject_hint
from .errors import AdminHTTPError, unauthorized

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _routers() -> list:
    # W3-A / W4-A: add one import + entry each (shared contract §1).
    from .routers import (access, devices, display, enrollment as enrollment_codes, logger_definition,
                          plans, settings, vehicles)
    return [vehicles.router, devices.router, enrollment_codes.router, plans.router,
            display.router, logger_definition.router, settings.router,
            access.router]


def create_app(settings: AdminSettings | None = None) -> FastAPI:
    s = settings or AdminSettings.from_env()
    s.validate()                                  # fail closed: refuse to start
    @asynccontextmanager
    async def lifespan(_app):
        store.require_schema()      # refuse to serve against an unknown schema (like api-v1)
        yield

    app = FastAPI(title="RomLogger admin API", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.admin_settings = s
    app.state.admin_verifier = Verifier(s)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method in MUTATING:
            ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return _err(415, "unsupported_media_type", "Content-Type: application/json が必要です")
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.exception_handler(AdminHTTPError)
    async def admin_error(_request: Request, exc: AdminHTTPError):
        return _err(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, exc: RequestValidationError):
        # Name the fields only; never echo submitted values (FastAPI's default does).
        fields = sorted({".".join(str(x) for x in e.get("loc", ())[1:]) or "body"
                         for e in exc.errors()})
        return _err(422, "invalid_request", "入力が不正です: " + ", ".join(fields)[:200])

    @app.exception_handler(psycopg.OperationalError)
    async def db_down(_request: Request, _exc: psycopg.OperationalError):
        return _err(503, "db_unavailable", "データベースに接続できません")

    @app.get("/healthz", include_in_schema=False)
    def healthz(request: Request):
        """Liveness for the Web Console probe: internal client token only, no user data."""
        if not hmac.compare_digest(request.headers.get(CLIENT_HEADER, "").encode(), s.internal_token.encode()):
            raise unauthorized()
        return {"status": "ok"}

    @app.get("/admin/v1/me")
    def me(p: AdminPrincipal = Depends(require_manager)):
        return {"subject_hint": subject_hint(p.subject), "roles": sorted(p.roles), "owner": p.owner,
                "vehicle_count": len(p.vehicle_ids),
                "features": {"enrollment": enrollment.enabled()}}

    for router in _routers():
        deps = {getattr(d.dependency, "__name__", "") for d in router.dependencies}
        if not deps & {"require_owner", "require_manager"}:
            raise RuntimeError("admin router without an authentication dependency")
        app.include_router(router)
    return app


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status,
                        headers={"Cache-Control": "no-store"})
