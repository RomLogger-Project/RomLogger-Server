"""RomLogger Web Console API + static SPA.

Authentication is the app's own (docs/interfaces/web_auth_v1.md): local
username/password sessions and optional generic OIDC SSO in ``auth/``. The guard
middleware (auth/guard.py) requires a session for every ``/api/*`` route outside
the small allowlist, owner role for the access settings, and Origin/CSRF on every POST.
Cloudflare Access JWT re-verification (access.py) stays an optional outer check.
Every data endpoint first checks the DB read contract (contract.py) and fails
closed with 503 when it is not met.

Layout (docs/architecture.md): read routes per feature in ``routes/`` (each exposes
``register(app, ctx)``), SQL per feature in ``queries/``, shared validation in
``http.py``, and the management forwarding client in ``admin_client.py``. To add a
read feature: add ``queries/<name>.py`` + ``routes/<name>.py`` and list it in ROUTES.
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from . import __version__
from .access import HEADER as ACCESS_HEADER, AccessVerifier
from .admin_client import AdminClient
from .auth import ai_login, guard as auth_guard, routes as auth_routes
from .auth.service import AuthService
from .config import Settings, load
from .contract import ContractChecker
from .db import Database, DataError
from .http import Ctx, csv_safe, local_day_bounds  # noqa: F401  (re-exported for tests)
from .queries import analysis as q_analysis, pairing as q_pairing
from .routes import access, analysis, catalog, export, logs, trips

# Read feature routes, registered in this order.
ROUTES = (catalog, logs, analysis, trips, export, access)

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
}
TILE_ORIGIN = "https://tile.openstreetmap.org"


def _csp(tiles_origin: str) -> str:
    # Map tiles are the only possible external fetch, and only after explicit opt-in.
    img = "'self' data: blob:" + (f" {tiles_origin}" if tiles_origin else "")
    return ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"img-src {img}; connect-src 'self'; font-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


def _err(exc: DataError) -> JSONResponse:
    return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)


def create_app(settings: Settings | None = None, db: Database | None = None,
               verifier: AccessVerifier | None = None, admin: AdminClient | None = None,
               auth: AuthService | None = None) -> FastAPI:
    s = settings or load()
    auth = auth or AuthService(s)      # fails clearly when WEB_AUTH_DB_PATH is not writable
    if auth.accounts.setup_open:
        print("\nRomLogger: ブラウザーで初期設定の画面を開き、次の確認コードを入力してください"
              f"\nRomLogger: Open the web page and enter this setup code\n\n    {auth.accounts.code}\n", flush=True)
    if not s.cookie_secure:
        logging.getLogger("romlogger_web").warning(
            "WEB_COOKIE_SECURE=false: session cookie without Secure (isolated loopback tests only)")
    database = db or Database(s)
    checker = ContractChecker(database, s)
    admin = admin or AdminClient(s)
    if verifier is None and s.access_enabled:
        verifier = AccessVerifier(s.access_team_domain, s.access_aud)

    app = FastAPI(title="RomLogger Web Console", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    app.state.settings, app.state.db, app.state.checker, app.state.admin = s, database, checker, admin
    app.state.auth = auth

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if verifier is not None and not await run_in_threadpool(
                verifier.verify, request.headers.get(ACCESS_HEADER)):
            resp = JSONResponse({"error": {"code": "forbidden", "message": "アクセスが拒否されました"}},
                                status_code=403)
        else:
            resp = await auth_guard.check(request, auth) or await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        resp.headers.setdefault("Content-Security-Policy", _csp(TILE_ORIGIN))
        return resp

    @app.exception_handler(DataError)
    async def data_error(_request: Request, exc: DataError):
        return _err(exc)

    # ------------------------------------------------------------- meta
    @app.get("/api/health")
    def health():
        """Liveness only (no DB access)."""
        return {"status": "ok", "version": __version__}

    @app.get("/api/status")
    def status():
        result = checker.check(force=True)
        body = {"version": __version__, "display_tz": auth.s.display_tz,
                "contract": {k: result[k] for k in ("ok", "code", "schema_version", "problems")},
                "verified_schema_versions": list(s.schema_versions),
                "access_jwt_verification": s.access_enabled,
                "auth": {"mode": auth.mode, "insecure_cookie": not s.cookie_secure},
                "limits": {"series_max_params": s.series_max_params,
                           "series_max_span_hours": s.series_max_span_hours,
                           "series_max_points": s.series_max_points,
                           "runs_max_days": s.runs_max_days,
                           "export_max_rows": s.export_max_rows,
                           "export_max_span_days": s.export_max_span_days,
                           "gnss_break_seconds": s.gnss_break_seconds,
                           "gnss_max_accuracy_m": s.gnss_max_accuracy_m,
                           "series_break_seconds": s.series_break_seconds,
                           # Fixed safety bounds of the analysis queries (code constants, not
                           # settings): shown so the UI and operators can see them.
                           "analysis": {"max_targets": q_analysis.MAX_TARGETS,
                                        "max_hist_bins": q_analysis.MAX_HIST_BINS,
                                        "max_raw_per_param": q_pairing.MAX_RAW_PER_PARAM,
                                        "max_raw_per_request": q_pairing.MAX_RAW_PER_REQUEST,
                                        "max_scatter_points": q_pairing.MAX_SCATTER_POINTS,
                                        "max_tolerance_ms": q_pairing.MAX_TOLERANCE_MS}},
                "map_tiles": {"default": "off", "provider_origin": TILE_ORIGIN},
                "admin": admin.probe()}
        return JSONResponse(body, status_code=200 if result["ok"] else 503)

    # ------------------------------------------------------------- auth
    auth_routes.register(app, auth)
    ai_login.register(app, auth)

    # ------------------------------------------------------------- read features
    ctx = Ctx(s, database, checker, lambda: auth.s.display_tz)
    for module in ROUTES:
        module.register(app, ctx)

    # ------------------------------------------------------------- management (W3/W4)
    @app.api_route("/api/admin/{path:path}", methods=["GET", "POST"], include_in_schema=False)
    async def admin_forward(path: str, request: Request):
        # The guard already required a session, same-origin Origin and the session CSRF token.
        # Which vehicles the user may manage is decided by the management API.
        body = await request.body() if request.method == "POST" else b""
        return await run_in_threadpool(admin.forward, request, path, body, request.state.principal)

    # ------------------------------------------------------------- SPA
    static = Path(s.static_dir) if s.static_dir else None
    if static and static.is_dir():
        index = static / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise DataError(404, "not_found", "API が見つかりません")
            target = (static / path).resolve()
            if path and target.is_file() and static.resolve() in target.parents:
                # Vite puts a content hash in these names, so a changed file gets a new URL.
                headers = {"Cache-Control": "private, max-age=31536000, immutable"} if path.startswith("assets/") else None
                return FileResponse(target, headers=headers)
            return FileResponse(index)

    return app
