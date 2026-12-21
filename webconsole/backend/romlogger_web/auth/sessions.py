"""Server-side sessions (contract §4.4) and the session cookie (§4.3).

The cookie carries ``secrets.token_urlsafe(32)``; the store keeps only its SHA-256.
A new ID is issued on every login and password change (fixation defence). A session
ends at its absolute expiry, after the idle timeout, on logout, or when revoked
(password change, user disabled, auth mode change, OIDC client change, CLI).
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from .principal import WebPrincipal
from .store import AuthStore, sha256_hex

SECURE_COOKIE = "__Host-rl_session"
INSECURE_COOKIE = "rl_session"
TOUCH_EVERY_S = 30.0


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def allowed_methods(mode: str) -> tuple[str, ...]:
    return {"local": ("local",), "hybrid": ("local", "oidc"), "sso_only": ("oidc",)}.get(mode, ("local",))


@dataclass(frozen=True)
class Session:
    principal: WebPrincipal
    csrf_token: str
    expires_at: float
    idle_expires_at: float


class SessionManager:
    def __init__(self, store: AuthStore, max_hours: int, idle_minutes: int, secure: bool):
        self.store = store
        self.max_s = max_hours * 3600.0
        self.idle_s = idle_minutes * 60.0
        self.cookie_name = SECURE_COOKIE if secure else INSECURE_COOKIE
        self.secure = secure

    # ------------------------------------------------------------- lifecycle
    def create(self, conn, user_id: str, method: str) -> str:
        """Insert a new session inside the caller's transaction; returns the raw token."""
        token = secrets.token_urlsafe(32)
        now = self.store.now()
        conn.execute("INSERT INTO sessions(id_hash, user_id, method, csrf_token, created_at, "
                     "last_seen_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (sha256_hex(token), user_id, method, secrets.token_urlsafe(32), now, now,
                      now + self.max_s))
        return token

    def lookup(self, token: str | None) -> Session | None:
        if not token or len(token) > 128:
            return None
        h = sha256_hex(token)
        row = self.store.one(
            "SELECT s.*, u.username, u.role, u.disabled FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.id_hash = ?", (h,))
        if row is None:
            return None
        now = self.store.now()
        idle_exp = min(row["last_seen_at"] + self.idle_s, row["expires_at"])
        if (now >= row["expires_at"] or now >= idle_exp or row["disabled"]
                or row["method"] not in allowed_methods(self.store.mode())):
            with self.store.tx() as c:
                c.execute("DELETE FROM sessions WHERE id_hash = ?", (h,))
            return None
        if now - row["last_seen_at"] >= TOUCH_EVERY_S:
            with self.store.tx() as c:
                c.execute("UPDATE sessions SET last_seen_at = ? WHERE id_hash = ?", (now, h))
            idle_exp = min(now + self.idle_s, row["expires_at"])
        principal = WebPrincipal(user_id=row["user_id"], username=row["username"], role=row["role"],
                                 method=row["method"], session_ref=h[:16])
        return Session(principal, row["csrf_token"], row["expires_at"], idle_exp)

    def delete_token(self, conn, token: str | None) -> None:
        if token and len(token) <= 128:
            conn.execute("DELETE FROM sessions WHERE id_hash = ?", (sha256_hex(token),))

    # ------------------------------------------------------------- cookie
    def set_cookie(self, response, token: str) -> None:
        response.set_cookie(self.cookie_name, token, max_age=int(self.max_s), path="/",
                            secure=self.secure, httponly=True, samesite="lax")

    def clear_cookie(self, response) -> None:
        response.delete_cookie(self.cookie_name, path="/", secure=self.secure, httponly=True,
                               samesite="lax")
