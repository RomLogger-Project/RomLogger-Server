"""``/api/auth/*`` endpoints (contract §4). The guard has already enforced session,
role, Origin, CSRF and content type before any of these run."""
from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .guard import session_token
from .service import AuthError, AuthService

SECURE_BINDING = "__Host-rl_oidc"
INSECURE_BINDING = "rl_oidc"


def _err(e: AuthError) -> JSONResponse:
    return JSONResponse({"error": {"code": e.code, "message": e.message}}, status_code=e.status)


async def _body(request: Request) -> dict:
    raw = await request.body()
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise AuthError(422, "invalid_json", "JSON が不正です") from None
    if not isinstance(data, dict):
        raise AuthError(422, "invalid_request", "JSON オブジェクトを指定してください")
    return data


def _principal(request: Request):
    return getattr(request.state, "principal", None)


def register(app: FastAPI, auth: AuthService) -> None:
    binding_cookie = SECURE_BINDING if auth.s.cookie_secure else INSECURE_BINDING

    def session_response(token: str, sess, status: int = 200) -> JSONResponse:
        resp = JSONResponse(auth.session_view(sess), status_code=status)
        auth.sessions.set_cookie(resp, token)
        return resp

    @app.get("/api/auth/config")
    def auth_config():
        return auth.public_config()

    @app.post("/api/auth/login")
    async def login(request: Request):
        try:
            body = await _body(request)
            client = request.client.host if request.client else ""
            token, sess = await run_in_threadpool(auth.login, body.get("username"), body.get("password"),
                                                  client, session_token(request, auth))
        except AuthError as e:
            return _err(e)
        return session_response(token, sess)

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        await run_in_threadpool(auth.logout, _principal(request), session_token(request, auth))
        resp = Response(status_code=204)
        auth.sessions.clear_cookie(resp)
        return resp

    @app.get("/api/auth/session")
    def session(request: Request):
        sess = auth.sessions.lookup(session_token(request, auth))
        if sess is None:
            return _err(AuthError(401, "unauthenticated", "ログインが必要です"))
        return auth.session_view(sess)

    @app.post("/api/auth/password")
    async def password(request: Request):
        try:
            body = await _body(request)
            token, sess = await run_in_threadpool(auth.change_password, _principal(request),
                                                  body.get("current_password"), body.get("new_password"))
        except AuthError as e:
            return _err(e)
        return session_response(token, sess)

    @app.get("/api/auth/settings")
    def settings(request: Request):
        return auth.settings_view(_principal(request))

    @app.post("/api/auth/settings/mode")
    async def settings_mode(request: Request):
        principal = _principal(request)
        try:
            body = await _body(request)
            await run_in_threadpool(auth.set_mode, body.get("mode"), principal)
        except AuthError as e:
            return _err(e)
        resp = JSONResponse(auth.settings_view(principal))
        if auth.sessions.lookup(session_token(request, auth)) is None:
            auth.sessions.clear_cookie(resp)   # the operator's own session was revoked
        return resp

    @app.post("/api/auth/settings/unlink")
    async def settings_unlink(request: Request):
        principal = _principal(request)
        try:
            body = await _body(request)
            await run_in_threadpool(auth.unlink, body.get("user_id"), principal)
        except AuthError as e:
            return _err(e)
        resp = JSONResponse(auth.settings_view(principal))
        if auth.sessions.lookup(session_token(request, auth)) is None:
            auth.sessions.clear_cookie(resp)
        return resp

    @app.post("/api/auth/oidc/start")
    async def oidc_start(request: Request):
        try:
            body = await _body(request)
            purpose = body.get("purpose")
            principal = _principal(request)
            if purpose == "link" and not request.state.csrf_session_ok:
                principal = None            # link needs the session's own CSRF token
            url, binding = await run_in_threadpool(auth.oidc_start, purpose, principal)
        except AuthError as e:
            return _err(e)
        resp = JSONResponse({"authorization_url": url})
        resp.set_cookie(binding_cookie, binding, max_age=600, path="/", secure=auth.s.cookie_secure,
                        httponly=True, samesite="lax")
        return resp

    @app.get("/api/auth/oidc/callback")
    async def oidc_callback(request: Request):
        params = {k: request.query_params.get(k) for k in ("state", "code", "error")}
        result = await run_in_threadpool(auth.oidc_callback, params, request.cookies.get(binding_cookie),
                                         _principal(request), session_token(request, auth))
        resp = RedirectResponse(result.location, status_code=302)
        resp.delete_cookie(binding_cookie, path="/", secure=auth.s.cookie_secure, httponly=True, samesite="lax")
        if result.token:
            auth.sessions.set_cookie(resp, result.token)
        return resp
