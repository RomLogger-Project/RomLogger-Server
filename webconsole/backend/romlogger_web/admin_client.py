"""Forwarding client for management features (shared contract §4, W6-C §6).

The browser calls ``/api/admin/<path>``; this module forwards it to the internal admin
API ``<WEB_ADMIN_API_URL>/admin/v1/<path>``. Only GET and POST, only allow-listed path
shapes, and only for an authenticated principal. The assertion carries the role; the admin
API limits everybody who is not an owner to the vehicles they manage.

Exactly these headers go upstream: ``Accept``, ``Content-Type`` (POST), the internal
client token ``X-RomLogger-Admin-Client`` and ``X-RomLogger-Admin-Assertion`` - a fresh
HS256 JWT signed here per request with WEB_ADMIN_ASSERTION_KEY for the verified
principal, bound to the HTTP method and admin-api path (docs/interfaces/web_auth_v1.md
§6). Nothing the browser sent is copied: no Cloudflare Access JWT, cookies, e-mail or
client-supplied ``X-RomLogger-Admin-*`` header. CSRF is enforced before this point by
the auth guard (session-bound ``X-RomLogger-CSRF``); here POSTs still need a JSON body
of bounded size. Request/response bodies, assertions and keys are never logged.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import uuid

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .auth.principal import WebPrincipal
from .config import Settings

PATH_RE = re.compile(r"^[a-z0-9-]+(/[A-Za-z0-9-]+)*$")
QUERY_RE = re.compile(r"^[A-Za-z0-9_.,:=&%-]{0,512}$")
MAX_BODY = 64 * 1024
# Only the logger definition upload may be larger: 8 MiB as base64 plus the JSON around it
# (docs/interfaces/logger_definition_delivery_v1.md §4.1).
MAX_DEFINITION_BODY = 12 * 1024 * 1024
DEFINITION_RE = re.compile(r"^vehicles/[0-9a-f-]{36}/logger-definition$")
ASSERTION_ISSUER = "romlogger-web"
ASSERTION_AUDIENCE = "romlogger-admin-api"
ASSERTION_TTL_S = 60
MIN_KEY = 32
AMR = {"local": ["pwd"], "oidc": ["oidc"]}


def _json(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class AdminClient:
    def __init__(self, s: Settings):
        self.base = s.admin_api_url
        self.token = s.admin_internal_token
        self._key = s.admin_assertion_key.encode()
        self.timeout = s.admin_timeout_s

    @property
    def enabled(self) -> bool:
        return bool(self.base)

    def _open(self, method: str, url: str, headers: dict, body: bytes | None):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never via a proxy
        return opener.open(req, timeout=self.timeout)

    def probe(self) -> str:
        """'disabled' | 'ok' | 'unavailable' (liveness with the internal token, no user JWT)."""
        if not self.enabled:
            return "disabled"
        try:
            with self._open("GET", f"{self.base}/healthz", {"X-RomLogger-Admin-Client": self.token}, None) as r:
                return "ok" if r.status == 200 else "unavailable"
        except Exception:  # noqa: BLE001
            return "unavailable"

    def _key_ok(self) -> bool:
        return len(self._key) >= MIN_KEY and self._key != self.token.encode()

    def assertion(self, principal: WebPrincipal, method: str, htu: str) -> str:
        """Short-lived assertion for one admin-api request (contract §6)."""
        now = int(time.time())
        claims = {"iss": ASSERTION_ISSUER, "aud": ASSERTION_AUDIENCE, "sub": "web:" + principal.user_id,
                  "role": principal.role, "amr": AMR[principal.method], "iat": now,
                  "exp": now + ASSERTION_TTL_S, "jti": uuid.uuid4().hex, "htm": method, "htu": htu}
        return jwt.encode(claims, self._key, algorithm="HS256")

    def forward(self, request: Request, path: str, body: bytes, principal: WebPrincipal | None) -> Response:
        if not self.enabled:
            return _json(404, "not_found", "管理機能は無効です")
        if (not isinstance(principal, WebPrincipal) or principal.role not in ("owner", "viewer")
                or principal.method not in AMR or not principal.user_id):
            return _json(403, "forbidden", "この操作は許可されていません")
        if not self._key_ok():                       # fail closed on a misconfigured key
            return _json(503, "admin_unavailable", "管理APIの設定が不完全です")
        if not PATH_RE.match(path) or ".." in path:
            return _json(404, "not_found", "API が見つかりません")
        query = request.url.query
        if query and not QUERY_RE.match(query):
            return _json(422, "invalid_request", "クエリが不正です")
        method = request.method
        if method not in ("GET", "POST"):
            return _json(405, "method_not_allowed", "許可されていないメソッドです")
        htu = f"/admin/v1/{path}"
        # Built from scratch: nothing from the browser's headers is copied upstream.
        headers = {"X-RomLogger-Admin-Client": self.token, "Accept": "application/json",
                   "X-RomLogger-Admin-Assertion": self.assertion(principal, method, htu)}
        data = None
        if method == "POST":
            ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return _json(415, "unsupported_media_type", "Content-Type: application/json が必要です")
            if len(body) > (MAX_DEFINITION_BODY if DEFINITION_RE.match(path) else MAX_BODY):
                return _json(413, "too_large", "リクエストが大きすぎます")
            try:
                json.loads(body or b"{}")
            except ValueError:
                return _json(422, "invalid_json", "JSON が不正です")
            headers["Content-Type"] = "application/json"
            data = body or b"{}"
        url = self.base + htu + (f"?{query}" if query else "")
        try:
            with self._open(method, url, headers, data) as r:
                status, payload = r.status, r.read(2 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            status, payload = e.code, e.read(64 * 1024)
        except Exception:  # noqa: BLE001
            return _json(503, "admin_unavailable", "管理APIに接続できません")
        try:
            json.loads(payload or b"null")
        except ValueError:
            return _json(502, "admin_bad_response", "管理APIの応答が不正です")
        return Response(payload, status_code=status, media_type="application/json")
