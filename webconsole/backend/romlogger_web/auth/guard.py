"""Request guard (contract §4.1–4.3): authentication, roles, Origin/CSRF, headers.

Order for every request:
1. Optional Cloudflare Access JWT re-verification (unchanged; runs first).
2. Non-``/api`` paths (SPA shell and static assets) pass through: they carry no data.
   ``/oauth/*`` checks its caller itself (ai_login.py).
3. The session cookie is resolved; a valid session puts a :class:`WebPrincipal`
   into ``request.state.principal``.
4. ``/api/*`` outside the allowlist without a session → 401 ``unauthenticated``.
5. ``/api/auth/settings*`` needs role owner → 403 ``forbidden``. ``/api/admin/*`` only needs the
   session: the management API limits everybody else to the vehicles they manage
   (vehicle_access_v1.md).
6. Every non-GET request: same-origin ``Origin`` and ``X-RomLogger-CSRF`` (the session's
   CSRF token, or ``1`` for the pre-login POSTs) → 403 ``csrf_rejected``;
   ``Content-Type: application/json`` → 415.
Security headers and the CSP are added to every response.
"""
from __future__ import annotations

import hmac
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .service import AuthService

# Exactly the allowlist of contract §4.1 (method, path).
PUBLIC = {("GET", "/api/health"), ("GET", "/api/auth/config"),
          ("POST", "/api/auth/login"), ("POST", "/api/auth/oidc/start"),
          ("GET", "/api/auth/oidc/callback")}
# POSTs that may be sent before login with ``X-RomLogger-CSRF: 1``.
PRE_LOGIN_POSTS = {"/api/auth/login", "/api/auth/oidc/start", "/api/auth/setup"}
SETUP = ("POST", "/api/auth/setup")        # public only until the first owner exists
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
MAX_AUTH_BODY = 16 * 1024


def _json(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def owner_only(path: str) -> bool:
    return path.startswith("/api/auth/settings")


def same_origin(request: Request, public_origin: str) -> bool:
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return False
    if public_origin:
        return hmac.compare_digest(origin.rstrip("/"), public_origin)
    o = urlsplit(origin)
    return bool(o.scheme in ("http", "https") and o.netloc and o.netloc == request.headers.get("host", ""))


def route_path(request: Request) -> str:
    """The path as the router matches it (without an ASGI root_path), so a deployment under
    a sub-path cannot slip /x/api/... past the guard (W6 review P2-1)."""
    path = request.scope.get("path", "") or "/"
    root = (request.scope.get("root_path") or "").rstrip("/")
    if root and (path == root or path.startswith(root + "/")):
        path = path[len(root):] or "/"
    return path


def session_token(request: Request, auth: AuthService) -> str | None:
    return auth.session_cookie.get(request)


async def check(request: Request, auth: AuthService) -> JSONResponse | None:
    """Returns an error response, or None and sets request.state.principal/csrf_ok."""
    path, method = route_path(request), request.method.upper()
    request.state.csrf_session_ok = False
    if not path.startswith("/api/") and path != "/api":
        return None
    token = session_token(request, auth)
    sess = await run_in_threadpool(auth.sessions.lookup, token) if token else None
    if sess is not None:
        request.state.principal = sess.principal
    public = (method, path) in PUBLIC or (method, path) == SETUP and auth.accounts.setup_open
    if not public and sess is None:
        return _json(401, "unauthenticated", "ログインが必要です")
    if owner_only(path) and (sess is None or sess.principal.role != "owner"):
        return _json(403, "forbidden", "この操作の権限がありません")
    if method not in SAFE_METHODS:
        if not same_origin(request, auth.s.public_origin):
            return _json(403, "csrf_rejected", "リクエスト元を確認できません")
        header = request.headers.get("x-romlogger-csrf") or ""
        if sess is not None and hmac.compare_digest(header.encode(), sess.csrf_token.encode()):
            request.state.csrf_session_ok = True
        elif not (path in PRE_LOGIN_POSTS and header == "1"):
            return _json(403, "csrf_rejected", "リクエスト元を確認できません")
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return _json(415, "unsupported_media_type", "Content-Type: application/json が必要です")
        if path.startswith("/api/auth/"):
            if "content-length" not in request.headers:     # e.g. chunked: size unknown up front
                return _json(411, "length_required", "Content-Length が必要です")
            try:
                if int(request.headers.get("content-length") or 0) > MAX_AUTH_BODY:
                    return _json(413, "too_large", "リクエストが大きすぎます")
            except ValueError:
                return _json(400, "invalid_request", "Content-Length が不正です")
    return None
