"""Management API application factory.

Routers register themselves in ROUTERS (one line each). Every router must depend on
``auth.require_owner``; ``create_app`` additionally checks that at startup.
"""
from __future__ import annotations

import hmac

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from ..principal import Principal
from .auth import CLIENT_HEADER, AdminSettings, Verifier, require_owner, subject_hint
from .errors import AdminHTTPError, unauthorized

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def _routers() -> list:
    # W3-A / W4-A: add one import + entry each (shared contract §1).
    return []


def create_app(settings: AdminSettings | None = None) -> FastAPI:
    s = settings or AdminSettings.from_env()
    s.validate()                                  # fail closed: refuse to start
    app = FastAPI(title="RomLogger admin API", docs_url=None, redoc_url=None, openapi_url=None)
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

    @app.get("/healthz", include_in_schema=False)
    def healthz(request: Request):
        """Liveness for the Web Console probe: internal client token only, no user data."""
        if not hmac.compare_digest(request.headers.get(CLIENT_HEADER, "").encode(), s.internal_token.encode()):
            raise unauthorized()
        return {"status": "ok"}

    @app.get("/admin/v1/me")
    def me(p: Principal = Depends(require_owner)):
        return {"subject_hint": subject_hint(p.subject), "roles": sorted(p.roles),
                "vehicle_count": len(p.vehicle_ids)}

    for router in _routers():
        deps = {getattr(d.dependency, "__name__", "") for d in router.dependencies}
        if "require_owner" not in deps:
            raise RuntimeError("admin router without require_owner dependency")
        app.include_router(router)
    return app


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status,
                        headers={"Cache-Control": "no-store"})
