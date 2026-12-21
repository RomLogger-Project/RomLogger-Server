"""Forwarding client for management features (shared contract §4).

The browser calls ``/api/admin/<path>``; this module forwards it to the internal admin
API ``<WEB_ADMIN_API_URL>/admin/v1/<path>``. Only GET and POST, only allow-listed path
shapes, and only these headers are forwarded: the Cloudflare Access JWT, Content-Type,
and the internal client token added here. Nothing about the user (e-mail headers etc.)
is forwarded; authorisation happens in the admin API. POSTs must pass the CSRF checks
(same-origin ``Origin``, JSON body, ``X-RomLogger-CSRF: 1``) before anything is sent.
Request/response bodies are never logged.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .config import Settings

PATH_RE = re.compile(r"^[a-z0-9-]+(/[A-Za-z0-9-]+)*$")
QUERY_RE = re.compile(r"^[A-Za-z0-9_.,:=&%-]{0,512}$")
MAX_BODY = 64 * 1024
JWT_HEADER = "cf-access-jwt-assertion"


def _json(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    host = request.headers.get("host", "")
    o = urlsplit(origin)
    return bool(o.scheme in ("http", "https") and o.netloc and o.netloc == host)


class AdminClient:
    def __init__(self, s: Settings):
        self.base = s.admin_api_url
        self.token = s.admin_internal_token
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

    def forward(self, request: Request, path: str, body: bytes) -> Response:
        if not self.enabled:
            return _json(404, "not_found", "管理機能は無効です")
        if not PATH_RE.match(path) or ".." in path:
            return _json(404, "not_found", "API が見つかりません")
        query = request.url.query
        if query and not QUERY_RE.match(query):
            return _json(422, "invalid_request", "クエリが不正です")
        headers = {"X-RomLogger-Admin-Client": self.token, "Accept": "application/json"}
        jwt = request.headers.get(JWT_HEADER)
        if jwt:
            headers["Cf-Access-Jwt-Assertion"] = jwt
        data = None
        if request.method == "POST":
            ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if not _same_origin(request) or request.headers.get("x-romlogger-csrf") != "1":
                return _json(403, "csrf_rejected", "リクエスト元を確認できません")
            if ctype != "application/json":
                return _json(415, "unsupported_media_type", "Content-Type: application/json が必要です")
            if len(body) > MAX_BODY:
                return _json(413, "too_large", "リクエストが大きすぎます")
            try:
                json.loads(body or b"{}")
            except ValueError:
                return _json(422, "invalid_json", "JSON が不正です")
            headers["Content-Type"] = "application/json"
            data = body or b"{}"
        url = f"{self.base}/admin/v1/{path}" + (f"?{query}" if query else "")
        try:
            with self._open(request.method, url, headers, data) as r:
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
