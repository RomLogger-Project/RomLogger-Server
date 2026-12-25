"""``/api/auth/*`` endpoints (contract §4). The guard has already enforced session,
role, Origin, CSRF and content type before any of these run."""
from __future__ import annotations

import ipaddress
import json

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .cookies import Cookie
from .guard import session_token
from .ratelimit import StartThrottle
from .service import AuthError, AuthService

BINDING_COOKIE = "rl_oidc"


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


def client_address(request: Request, s) -> tuple[str, bool]:
    """(address, is_real_client). The header is used only from a configured trusted proxy."""
    peer = request.client.host if request.client else ""
    if s.trusted_proxies and s.client_ip_header:
        try:
            peer_ip = ipaddress.ip_address(peer)
        except ValueError:
            return peer, False
        if any(peer_ip in net for net in s.trusted_proxies):
            raw = request.headers.get(s.client_ip_header, "")
            value = raw.split(",")[-1].strip()      # X-Forwarded-For: the entry our proxy appended
            try:
                return str(ipaddress.ip_address(value)), True
            except ValueError:
                return peer, False
    return peer, False


def _principal(request: Request):
    return getattr(request.state, "principal", None)


def register(app: FastAPI, auth: AuthService) -> None:
    start_throttle = StartThrottle()
    binding_cookie = Cookie(auth.base, BINDING_COOKIE)

    def set_session(request: Request, resp, token: str) -> None:
        auth.session_cookie.set(request, resp, token, int(auth.sessions.max_s))

    def session_response(request: Request, token: str, sess) -> JSONResponse:
        resp = JSONResponse(auth.session_view(sess))
        set_session(request, resp, token)
        return resp

    def settings_action(path: str, run) -> None:
        """POST ``path`` (owner only, see the guard): run(body, request), answer with the settings."""
        @app.post("/api/auth/settings/" + path, name="auth_settings_" + path)
        async def action(request: Request):
            principal = _principal(request)
            try:
                body = await _body(request)
                await run_in_threadpool(run, body, request)
            except AuthError as e:
                return _err(e)
            resp = JSONResponse(auth.settings_view(principal))
            if auth.sessions.lookup(session_token(request, auth)) is None:
                auth.session_cookie.clear(request, resp)   # the operator's own session was revoked
            return resp

    @app.get("/api/auth/config")
    def auth_config():
        return auth.public_config()

    @app.post("/api/auth/login")
    async def login(request: Request):
        try:
            body = await _body(request)
            client, trusted = client_address(request, auth.s)
            token, sess = await run_in_threadpool(auth.login, body.get("username"), body.get("password"),
                                                  client, session_token(request, auth), trusted)
        except AuthError as e:
            return _err(e)
        return session_response(request, token, sess)

    @app.post("/api/auth/setup")
    async def setup(request: Request):
        try:
            body = await _body(request)
            token, sess = await run_in_threadpool(auth.accounts.setup, body.get("code"), body.get("username"),
                                                  body.get("password"))
        except AuthError as e:
            return _err(e)
        return session_response(request, token, sess)

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        await run_in_threadpool(auth.logout, _principal(request), session_token(request, auth))
        resp = Response(status_code=204)
        auth.session_cookie.clear(request, resp)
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
        return session_response(request, token, sess)

    @app.get("/api/auth/settings")
    def settings(request: Request):
        return auth.settings_view(_principal(request))

    settings_action("mode", lambda b, r: auth.set_mode(b.get("mode"), _principal(r)))
    settings_action("unlink", lambda b, r: auth.unlink(b.get("user_id"), _principal(r)))
    settings_action("oidc", lambda b, r: auth.save_oidc(b, r.headers["origin"], _principal(r)))
    settings_action("oidc-remove", lambda b, r: auth.clear_oidc(_principal(r)))
    settings_action("display-tz", lambda b, r: auth.save_display_tz(b.get("display_tz"), _principal(r)))
    settings_action("user-create", lambda b, r: auth.accounts.create(b, _principal(r)))
    settings_action("user-update", lambda b, r: auth.accounts.update(b, _principal(r)))
    settings_action("user-password", lambda b, r: auth.accounts.reset_password(b, _principal(r)))

    @app.post("/api/auth/oidc/start")
    async def oidc_start(request: Request):
        try:
            if not start_throttle.allow(client_address(request, auth.s)[0]):
                raise AuthError(429, "too_many_attempts", "試行回数が多すぎます。しばらく待ってから再試行してください")
            body = await _body(request)
            purpose = body.get("purpose")
            principal = _principal(request)
            if purpose == "link" and not request.state.csrf_session_ok:
                principal = None            # link needs the session's own CSRF token
            url, binding = await run_in_threadpool(auth.oidc_start, purpose, principal,
                                                   body.get("return_to"))
        except AuthError as e:
            return _err(e)
        resp = JSONResponse({"authorization_url": url})
        binding_cookie.set(request, resp, binding, 600)
        return resp

    @app.get("/api/auth/oidc/callback")
    async def oidc_callback(request: Request):
        params = {k: request.query_params.get(k) for k in ("state", "code", "error")}
        result = await run_in_threadpool(auth.oidc_callback, params, binding_cookie.get(request),
                                         _principal(request), session_token(request, auth))
        resp = RedirectResponse(result.location, status_code=302)
        binding_cookie.clear(request, resp)
        if result.token:
            set_session(request, resp, result.token)
        return resp
