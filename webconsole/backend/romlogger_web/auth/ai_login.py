"""Login for AI applications with the accounts of this Web Console (web_auth_v1.md §8).

The product MCP server is the OAuth server that ChatGPT and Claude see. When it needs to know
who the user is, it sends the browser to ``GET /oauth/authorize`` here; an existing or new Web
login answers with a one-time code, which the MCP server exchanges and later checks over the
internal network (``POST /oauth/token``, ``POST /oauth/introspect``). There is exactly one
client, and the redirect must return to the same host, so this is not a general OAuth server.

Tokens are random and stored as SHA-256. Every check looks at the current state of the user, so
disabling an account or changing its password ends its AI connections immediately.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from .service import AuthService
from .sessions import allowed_methods
from .store import sha256_hex

CLIENT_ID = "romlogger-mcp"
ISSUER = "romlogger"                 # MCP subjects are "romlogger|<user id>", on any domain
SCOPES = ("telemetry.read", "plan.draft")
CALLBACK_PATH = "/auth/callback"
CODE_TTL_S = 60.0
ACCESS_TTL_S = 3600.0
REFRESH_TTL_S = 90 * 86400.0
MAX_BODY = 16 * 1024
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class OAuthError(Exception):
    def __init__(self, error: str, status: int = 400):
        super().__init__(error)
        self.error, self.status = error, status


class AiLogin:
    def __init__(self, auth: AuthService):
        self.auth, self.store = auth, auth.store
        self.secret = auth.s.mcp_client_secret

    def client_ok(self, client_id: str, secret: str) -> bool:
        return hmac.compare_digest(client_id.encode(), CLIENT_ID.encode()) \
            and hmac.compare_digest(secret.encode(), self.secret.encode())

    def new_code(self, principal, redirect_uri: str, challenge: str, scope: str) -> str:
        code, now = secrets.token_urlsafe(32), self.store.now()
        with self.store.tx() as c:
            c.execute("DELETE FROM oauth_codes WHERE expires_at <= ?", (now,))
            c.execute("DELETE FROM oauth_tokens WHERE expires_at <= ?", (now,))
            c.execute("INSERT INTO oauth_codes(code_hash, user_id, method, redirect_uri, code_challenge, scope, "
                      "expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (sha256_hex(code), principal.user_id, principal.method, redirect_uri, challenge, scope,
                       now + CODE_TTL_S))
            self.store.audit("ai_authorize", "ok", principal.user_id, conn=c)
        return code

    def _user_ok(self, row) -> bool:
        user = self.store.user_by_id(row["user_id"])
        return user is not None and not user["disabled"] and row["method"] in allowed_methods(self.auth.mode)

    def _issue(self, c, kind: str, ttl: float, row) -> str:
        token = secrets.token_urlsafe(32)
        c.execute("INSERT INTO oauth_tokens(token_hash, kind, user_id, method, scope, expires_at) "
                  "VALUES (?, ?, ?, ?, ?, ?)",
                  (sha256_hex(token), kind, row["user_id"], row["method"], row["scope"], self.store.now() + ttl))
        return token

    def exchange(self, form: dict) -> dict:
        now = self.store.now()
        with self.store.tx() as c:               # single use: gone after the first attempt
            h = sha256_hex(form.get("code", ""))
            row = c.execute("SELECT * FROM oauth_codes WHERE code_hash = ?", (h,)).fetchone()
            c.execute("DELETE FROM oauth_codes WHERE code_hash = ?", (h,))
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if (row is None or row["expires_at"] <= now or row["redirect_uri"] != form.get("redirect_uri")
                or not hmac.compare_digest(challenge, row["code_challenge"]) or not self._user_ok(row)):
            raise OAuthError("invalid_grant")
        with self.store.tx() as c:
            access = self._issue(c, "access", ACCESS_TTL_S, row)
            refresh = self._issue(c, "refresh", REFRESH_TTL_S, row)
        return self._response(access, refresh, row["scope"])

    def refresh(self, form: dict) -> dict:
        token = form.get("refresh_token", "")
        h, now = sha256_hex(token), self.store.now()
        row = self.store.one("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh'", (h,))
        if row is None or row["expires_at"] <= now or not self._user_ok(row):
            raise OAuthError("invalid_grant")
        with self.store.tx() as c:
            # Revoked between the read and this transaction: do not issue.
            if not c.execute("UPDATE oauth_tokens SET expires_at = ? WHERE token_hash = ?",
                             (now + REFRESH_TTL_S, h)).rowcount:
                raise OAuthError("invalid_grant")
            access = self._issue(c, "access", ACCESS_TTL_S, row)
        return self._response(access, token, row["scope"])

    @staticmethod
    def _response(access: str, refresh: str, scope: str) -> dict:
        return {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL_S),
                "refresh_token": refresh, "scope": scope}

    def introspect(self, token: str) -> dict:
        row = self.store.one("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'access'",
                             (sha256_hex(token),))
        user = row and self.store.user_by_id(row["user_id"])
        if row is None or row["expires_at"] <= self.store.now() or not self._user_ok(row):
            return {"active": False}
        # web_role: whether the MCP server uses the owner's grants or the shared vehicles.
        return {"active": True, "iss": ISSUER, "sub": row["user_id"], "web_role": user["role"],
                "client_id": CLIENT_ID,
                "scope": row["scope"], "exp": int(row["expires_at"]), "token_type": "Bearer"}


def _redirect_ok(uri: str, request: Request, public_origin: str) -> bool:
    try:
        u = urlsplit(uri)
    except ValueError:
        return False
    host = urlsplit(public_origin).netloc if public_origin else request.headers.get("host", "")
    return (u.scheme in ("https", "http") and bool(host) and u.netloc == host
            and u.path == CALLBACK_PATH and not u.query and not u.fragment)


async def _form(request: Request, ai: AiLogin) -> dict:
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise OAuthError("invalid_request", 413)
    try:
        form = {k: v[0] for k, v in parse_qs(raw.decode("ascii"), keep_blank_values=True).items()}
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            client_id, _, secret = base64.b64decode(header[6:], validate=True).decode().partition(":")
        else:
            client_id, secret = form.get("client_id", ""), form.get("client_secret", "")
    except (UnicodeDecodeError, binascii.Error, ValueError):
        raise OAuthError("invalid_request") from None
    if not ai.client_ok(client_id, secret):
        raise OAuthError("invalid_client", 401)
    return form


def register(app: FastAPI, auth: AuthService) -> None:
    if not auth.s.mcp_client_secret:
        return
    ai = AiLogin(auth)

    def error(exc: OAuthError) -> JSONResponse:
        return JSONResponse({"error": exc.error}, status_code=exc.status, headers=NO_STORE)

    @app.get("/oauth/authorize", include_in_schema=False)
    async def authorize(request: Request):
        q = request.query_params
        redirect_uri, state = q.get("redirect_uri", ""), q.get("state", "")
        challenge = q.get("code_challenge", "")
        if (q.get("client_id") != CLIENT_ID or not _redirect_ok(redirect_uri, request, auth.s.public_origin)
                or len(state) > 2048 or len(request.url.query) > 8192):
            return error(OAuthError("invalid_request"))
        if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" \
                or not 43 <= len(challenge) <= 128:
            return RedirectResponse(redirect_uri + "?" + urlencode({"error": "invalid_request", "state": state}), 302)
        sess = await run_in_threadpool(auth.sessions.lookup, auth.session_cookie.get(request))
        if sess is None:
            back = "/oauth/authorize?" + request.url.query
            return RedirectResponse("/login?redirect=" + quote(back, safe=""), 302, headers=NO_STORE)
        scope = " ".join(x for x in SCOPES if x in q.get("scope", "").split())
        code = await run_in_threadpool(ai.new_code, sess.principal, redirect_uri, challenge, scope)
        return RedirectResponse(redirect_uri + "?" + urlencode({"code": code, "state": state}), 302, headers=NO_STORE)

    # The two endpoints below are called by the MCP server on the internal network and are not
    # routed by the public entrance. They need the client secret in any case.
    @app.post("/oauth/token", include_in_schema=False)
    async def token(request: Request):
        try:
            form = await _form(request, ai)
            grant = {"authorization_code": ai.exchange, "refresh_token": ai.refresh}.get(form.get("grant_type", ""))
            if grant is None:
                raise OAuthError("unsupported_grant_type")
            return JSONResponse(await run_in_threadpool(grant, form), headers=NO_STORE)
        except OAuthError as exc:
            return error(exc)

    @app.post("/oauth/introspect", include_in_schema=False)
    async def introspect(request: Request):
        try:
            form = await _form(request, ai)
            return JSONResponse(await run_in_threadpool(ai.introspect, form.get("token", "")), headers=NO_STORE)
        except OAuthError as exc:
            return error(exc)
