"""Cookies with and without ``Secure`` (contract §4.3).

``WEB_COOKIE_SECURE=true`` (default) uses ``__Host-`` names with ``Secure`` only, ``false``
the plain names only. ``auto`` decides per request: https gets the ``__Host-`` cookie, http
(first start on a LAN, before a domain exists) the plain one. A plain cookie is ignored on a
request that is known to be https, so it cannot be planted from an http page.
"""
from __future__ import annotations

from fastapi import Request

from ..config import Settings


def is_https(request: Request) -> bool:
    """The browser's own scheme: Origin on POSTs, else what the entrance reports."""
    origin = request.headers.get("origin", "")
    proto = request.headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower()
    return origin.startswith("https://") or proto == "https" or request.url.scheme == "https"


class Cookie:
    def __init__(self, s: Settings, name: str):
        self.secure_name, self.plain_name = "__Host-" + name, name
        self.auto, self.secure = s.cookie_auto, s.cookie_secure

    def _is_secure(self, request: Request) -> bool:
        return is_https(request) if self.auto else self.secure

    def get(self, request: Request) -> str | None:
        if not self.auto:
            return request.cookies.get(self.secure_name if self.secure else self.plain_name)
        value = request.cookies.get(self.secure_name)
        return value if value or is_https(request) else request.cookies.get(self.plain_name)

    def set(self, request: Request, response, value: str, max_age: int) -> None:
        secure = self._is_secure(request)
        response.set_cookie(self.secure_name if secure else self.plain_name, value, max_age=max_age,
                            path="/", secure=secure, httponly=True, samesite="lax")

    def clear(self, request: Request, response) -> None:
        for secure in ((True, False) if self.auto else (self.secure,)):
            response.delete_cookie(self.secure_name if secure else self.plain_name, path="/",
                                   secure=secure, httponly=True, samesite="lax")
