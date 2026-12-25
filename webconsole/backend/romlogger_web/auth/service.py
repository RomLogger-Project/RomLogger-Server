"""Auth business logic shared by the HTTP routes and the CLI.

Errors are raised as :class:`AuthError` (status, code, message) and turned into the
usual ``{"error": {...}}`` JSON by the routes. Nothing here logs secrets.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass

from ..config import Settings
from . import passwords, webconfig
from .cookies import Cookie
from .oidc import OidcClient, OidcError, new_code_verifier
from .principal import WebPrincipal
from .ratelimit import RateLimiter, client_key, user_key
from .sessions import SESSION_COOKIE, Session, SessionManager, allowed_methods, iso
from .store import MODES, AuthStore, sha256_hex

PENDING_TTL_S = 600.0
PENDING_MAX = 5000
# A page of this app to return to after an SSO login (never another site).
RETURN_RE = re.compile(r"^/(?![/\\])[\x21-\x5b\x5d-\x7e]{0,4000}$")



def _busy() -> "AuthError":
    return AuthError(503, "busy", "混雑しています。しばらく待ってから再試行してください")


def _verify(password_hash, password) -> bool:
    try:
        return passwords.verify(password_hash, password)
    except passwords.Busy:
        raise _busy() from None


def hash_or_busy(password) -> str:
    try:
        return passwords.hash_password(password)
    except passwords.Busy:
        raise _busy() from None


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


@dataclass
class CallbackResult:
    location: str
    token: str | None = None          # new session cookie to set


def replace_identity(store: AuthStore, c, issuer: str, user_id: str, subject: str, now: float,
                     verified_at: float | None) -> int:
    """Link ``user_id`` to (issuer, subject), replacing any previous identity for that issuer.

    When the subject changes, the user's existing OIDC sessions were created by the old
    identity and are revoked in the same transaction (local sessions are kept). Returns the
    number of revoked sessions. ``verified_at``: ``now`` for a Web link (the IdP just
    verified the subject), ``None`` for a CLI link (verified at the first SSO login).
    """
    prev = c.execute("SELECT subject FROM oidc_identities WHERE issuer = ? AND user_id = ?",
                     (issuer, user_id)).fetchone()
    revoked = 0
    if prev is not None and prev["subject"] != subject:
        revoked = store.end_logins(c, user_id, "oidc")
    c.execute("DELETE FROM oidc_identities WHERE issuer = ? AND user_id = ?", (issuer, user_id))
    c.execute("INSERT INTO oidc_identities(issuer, subject, user_id, created_at, verified_at) "
              "VALUES (?, ?, ?, ?, ?)", (issuer, subject, user_id, now, verified_at))
    return revoked


def oidc_fingerprint(s: Settings) -> str:
    if not s.oidc_configured:
        return ""
    return hashlib.sha256(f"{s.oidc_issuer}\n{s.oidc_client_id}".encode()).hexdigest()


class AuthService:
    def __init__(self, s: Settings, store: AuthStore | None = None, oidc: OidcClient | None = None,
                 apply_fingerprint: bool = True):
        self.base = s                  # from the environment
        self.store = store or AuthStore(s.auth_db_path)
        self.s = s = webconfig.effective(s, self.store)
        self.sessions = SessionManager(self.store, s.session_max_hours, s.session_idle_minutes)
        self.session_cookie = Cookie(s, SESSION_COOKIE)
        self.limiter = RateLimiter(self.store)
        self.oidc = oidc or (OidcClient(s) if s.oidc_configured else None)
        from .accounts import Accounts
        self.accounts = Accounts(self)
        if apply_fingerprint:          # the app does this at startup; the CLI never does
            self._apply_oidc_fingerprint()

    # ------------------------------------------------------------- startup
    def _apply_oidc_fingerprint(self) -> None:
        """If issuer/client_id changed since the last start, end all OIDC sessions."""
        fp = oidc_fingerprint(self.s)
        with self.store.tx() as c:
            row = c.execute("SELECT value FROM settings WHERE key = 'oidc_fingerprint'").fetchone()
            if row is None or row["value"] != fp:
                n = self.store.end_logins(c, method="oidc")
                c.execute("DELETE FROM oidc_pending")
                self.store.set_setting(c, "oidc_fingerprint", fp)
                if row is not None:
                    self.store.audit("oidc_config_changed", "ok", detail=f"revoked={n}", conn=c)

    # ------------------------------------------------------------- views
    @property
    def mode(self) -> str:
        return self.store.mode()

    def public_config(self) -> dict:
        mode = self.mode
        return {"mode": mode, "local_enabled": mode != "sso_only",
                "sso": {"available": bool(self.oidc) and mode != "local", "label": self.s.oidc_label},
                "setup_required": not self.store.has_owner(), "browser_setup": self.accounts.setup_open}

    def session_view(self, sess: Session) -> dict:
        p = sess.principal
        return {"user": {"id": p.user_id, "username": p.username, "role": p.role},
                "method": p.method, "mode": self.mode, "expires_at": iso(sess.expires_at),
                "idle_expires_at": iso(sess.idle_expires_at), "csrf_token": sess.csrf_token}

    def _identity(self, user_id: str):
        if not self.s.oidc_configured:
            return None
        return self.store.one("SELECT * FROM oidc_identities WHERE issuer = ? AND user_id = ?",
                              (self.s.oidc_issuer, user_id))

    def settings_view(self, principal: WebPrincipal) -> dict:
        s = self.s
        linked = {r["user_id"]: r for r in self.store.all(
            "SELECT * FROM oidc_identities WHERE issuer = ?", (s.oidc_issuer,))} if s.oidc_configured else {}
        users = [{"id": u["id"], "username": u["username"], "role": u["role"],
                  "has_password": bool(u["password_hash"]), "sso_linked": u["id"] in linked,
                  "disabled": bool(u["disabled"]),
                  "last_login_at": iso(u["last_login_at"]) if u["last_login_at"] else None}
                 for u in self.store.users()]
        me = linked.get(principal.user_id)
        return {"mode": self.mode,
                "oidc": {"configured": s.oidc_configured, "issuer": s.oidc_issuer or None,
                         "client_id": s.oidc_client_id or None, "redirect_uri": s.oidc_redirect_uri or None,
                         "scopes": s.oidc_scopes.split() if s.oidc_configured else [],
                         "client_secret_set": bool(s.oidc_client_secret), "label": s.oidc_label,
                         "locked": webconfig.oidc_locked(self.base)},
                "display_tz": {"value": s.display_tz, "locked": webconfig.tz_locked(self.base)},
                "ai_login": bool(s.mcp_client_secret),
                "users": users,
                "me": {"sso_linked": me is not None, "sso_verified": bool(me and me["verified_at"])}}

    # ------------------------------------------------------------- local login
    def login(self, username, password, client_addr: str, old_token: str | None,
              client_trusted: bool = False) -> tuple[str, Session]:
        if self.mode == "sso_only":
            raise AuthError(403, "local_disabled", "この環境ではパスワードでのログインは無効です")
        if not isinstance(username, str) or not isinstance(password, str) \
                or len(username) > 256 or len(password) > passwords.MAX_LEN * 4:
            raise AuthError(422, "invalid_request", "username と password を指定してください")
        norm = passwords.normalize_username(username)
        keys = {"user": user_key(norm), "client": client_key(client_addr)}
        locked = self.limiter.locked_kinds(keys)
        # A user lock always applies. A client lock applies fully only to a real client address
        # (trusted proxy header); a shared entrance address only turns failures into 429.
        if "user" in locked or ("client" in locked and client_trusted):
            self.store.audit("login", "locked")
            raise AuthError(429, "too_many_attempts", "試行回数が多すぎます。しばらく待ってから再試行してください")
        user = self.store.user_by_name(norm) if passwords.valid_username(norm) else None
        ok = _verify(user["password_hash"] if user else None, password)
        if not ok or user is None or user["disabled"]:
            newly = self.limiter.fail(keys)
            self.store.audit("login", "locked" if newly else "fail", user["id"] if user else None,
                             detail="local")
            if "client" in locked:
                raise AuthError(429, "too_many_attempts", "試行回数が多すぎます。しばらく待ってから再試行してください")
            raise AuthError(401, "invalid_credentials", "ユーザー名またはパスワードが違います")
        new_hash = hash_or_busy(password) if passwords.needs_rehash(user["password_hash"]) else None
        with self.store.tx() as c:
            self.limiter.clear_user(c, norm)
            self.sessions.delete_token(c, old_token)
            if new_hash:
                c.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                          (new_hash, self.store.now(), user["id"]))
            c.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (self.store.now(), user["id"]))
            token = self.sessions.create(c, user["id"], "local")
            self.store.audit("login", "ok", user["id"], detail="local", conn=c)
        return token, self.sessions.lookup(token)

    def logout(self, principal: WebPrincipal | None, token: str | None) -> None:
        with self.store.tx() as c:
            self.sessions.delete_token(c, token)
            if principal:
                self.store.audit("logout", "ok", principal.user_id, conn=c)

    def change_password(self, principal: WebPrincipal, current, new) -> tuple[str, Session]:
        if not isinstance(current, str) or not isinstance(new, str):
            raise AuthError(422, "invalid_request", "current_password と new_password を指定してください")
        user = self.store.user_by_id(principal.user_id)
        if user is None or not user["password_hash"]:
            raise AuthError(409, "no_password", "この利用者にはパスワードが設定されていません")
        keys = {"user": user_key(user["username_norm"])}
        if self.limiter.locked(keys):
            raise AuthError(429, "too_many_attempts", "試行回数が多すぎます。しばらく待ってから再試行してください")
        if not _verify(user["password_hash"], current[:passwords.MAX_LEN * 4]):
            self.limiter.fail(keys)
            self.store.audit("password_change", "fail", user["id"])
            raise AuthError(403, "invalid_credentials", "現在のパスワードが違います")
        err = passwords.policy_error(new)
        if err:
            raise AuthError(422, "weak_password", err)
        new_hash = hash_or_busy(new)
        with self.store.tx() as c:
            c.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                      (new_hash, self.store.now(), user["id"]))
            self.store.end_logins(c, user["id"])
            token = self.sessions.create(c, user["id"], principal.method)
            self.store.audit("password_change", "ok", user["id"], conn=c)
        return token, self.sessions.lookup(token)

    # ------------------------------------------------------------- mode / links
    def set_mode(self, mode, actor: WebPrincipal | None, *, via_cli: bool = False) -> int:
        """Change the auth mode and revoke sessions of methods no longer allowed."""
        if mode not in MODES:
            raise AuthError(422, "invalid_request", "mode は local / hybrid / sso_only のいずれかです")
        if mode != "local" and not self.s.oidc_configured:
            raise AuthError(409, "sso_not_configured", "OIDC が設定されていません")
        if mode == "sso_only":
            if via_cli:
                n = self.store.one(
                    "SELECT COUNT(*) AS n FROM oidc_identities i JOIN users u ON u.id = i.user_id "
                    "WHERE i.issuer = ? AND u.role = 'owner' AND u.disabled = 0", (self.s.oidc_issuer,))["n"]
                if n == 0:
                    raise AuthError(409, "sso_not_verified", "SSO を紐付けた owner がいません")
            else:
                ident = self._identity(actor.user_id) if actor else None
                if not ident or not ident["verified_at"]:
                    raise AuthError(409, "sso_not_verified",
                                    "sso_only にするには、操作者本人の SSO 紐付けと SSO ログイン成功が必要です")
        allowed = allowed_methods(mode)
        with self.store.tx() as c:
            old = self.store.get_setting("auth_mode", "local")
            self.store.set_setting(c, "auth_mode", mode)
            placeholders = ",".join("?" * len(allowed))
            n = c.execute(f"DELETE FROM sessions WHERE method NOT IN ({placeholders})", allowed).rowcount
            self.store.audit("cli_set_mode" if via_cli else "mode_change", "ok",
                             actor.user_id if actor else None, detail=f"{old}->{mode} revoked={n}", conn=c)
        return n

    def unlink(self, user_id, actor: WebPrincipal | None, *, via_cli: bool = False) -> None:
        if not isinstance(user_id, str) or self.store.user_by_id(user_id) is None:
            raise AuthError(404, "not_found", "利用者が見つかりません")
        if self.mode == "sso_only" and self.s.oidc_configured:
            others = self.store.one(
                "SELECT COUNT(*) AS n FROM oidc_identities i JOIN users u ON u.id = i.user_id "
                "WHERE i.issuer = ? AND u.role = 'owner' AND u.disabled = 0 AND u.id <> ?",
                (self.s.oidc_issuer, user_id))["n"]
            if others == 0:
                raise AuthError(409, "would_lock_out",
                                "sso_only では SSO を紐付けた最後の owner の紐付けを解除できません")
        with self.store.tx() as c:
            c.execute("DELETE FROM oidc_identities WHERE user_id = ?", (user_id,))
            self.store.end_logins(c, user_id, "oidc")
            self.store.audit("cli_unlink" if via_cli else "unlink", "ok", actor.user_id if actor else user_id,
                             conn=c)

    # ------------------------------------------------------------- settings in the browser
    def _reload(self, s: Settings) -> None:
        self.s, self.oidc = s, OidcClient(s) if s.oidc_configured else None
        self._apply_oidc_fingerprint()

    def save_oidc(self, body: dict, origin: str, actor: WebPrincipal) -> None:
        """Store the SSO provider after its discovery document has been read successfully."""
        if webconfig.oidc_locked(self.base):
            raise AuthError(409, "setting_locked", "SSO はサーバーの環境変数で設定されています")
        try:
            new = webconfig.candidate(self.s, body, origin)
        except webconfig.ConfigError as exc:
            raise AuthError(422, exc.code, "SSO の設定を確認してください") from None
        if self.mode == "sso_only" and oidc_fingerprint(new) != oidc_fingerprint(self.s):
            raise AuthError(409, "would_lock_out", "SSO のみのときは接続先を変更できません")
        try:
            OidcClient(new).discovery()
        except OidcError as exc:
            code = "oidc_issuer_mismatch" if "issuer does not match" in exc.reason else "oidc_unreachable"
            raise AuthError(422, code, "SSO の接続先を確認できませんでした") from None
        with self.store.tx() as c:
            webconfig.save_oidc(self.store, c, new)
            self.store.audit("oidc_settings", "ok", actor.user_id, detail="saved", conn=c)
        self._reload(webconfig.effective(self.base, self.store))

    def clear_oidc(self, actor: WebPrincipal) -> None:
        if webconfig.oidc_locked(self.base):
            raise AuthError(409, "setting_locked", "SSO はサーバーの環境変数で設定されています")
        if self.mode == "sso_only":
            raise AuthError(409, "would_lock_out", "SSO のみのときは設定を削除できません")
        with self.store.tx() as c:
            c.execute("DELETE FROM settings WHERE key = 'oidc'")
            self.store.set_setting(c, "auth_mode", "local")
            self.store.audit("oidc_settings", "ok", actor.user_id, detail="removed", conn=c)
        self._reload(webconfig.effective(self.base, self.store))

    def save_display_tz(self, value, actor: WebPrincipal) -> None:
        if webconfig.tz_locked(self.base):
            raise AuthError(409, "setting_locked", "タイムゾーンはサーバーの環境変数で設定されています")
        try:
            tz = webconfig.check_tz(value)
        except webconfig.ConfigError as exc:
            raise AuthError(422, exc.code, "タイムゾーンが不正です") from None
        with self.store.tx() as c:
            self.store.set_setting(c, "display_tz", tz)
            self.store.audit("display_tz", "ok", actor.user_id, conn=c)
        self.s = webconfig.effective(self.base, self.store)

    # ------------------------------------------------------------- OIDC
    def oidc_start(self, purpose, principal: WebPrincipal | None, return_to=None) -> tuple[str, str]:
        """Returns (authorization_url, binding cookie value)."""
        if purpose not in ("login", "link"):
            raise AuthError(422, "invalid_request", "purpose は login か link です")
        if self.oidc is None:
            raise AuthError(503, "sso_unavailable", "SSO は設定されていません")
        if purpose == "login" and self.mode == "local":
            raise AuthError(403, "sso_disabled", "この環境では SSO ログインは無効です")
        if purpose == "link" and principal is None:
            raise AuthError(401, "unauthenticated", "ログインが必要です")
        if return_to is not None and not (isinstance(return_to, str) and RETURN_RE.match(return_to)):
            return_to = None
        state, nonce, binding = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = new_code_verifier()
        try:
            url = self.oidc.authorization_url(state, nonce, verifier)
        except OidcError:
            raise AuthError(503, "sso_unavailable", "SSO の IdP に接続できません") from None
        now = self.store.now()
        with self.store.tx() as c:
            c.execute("DELETE FROM oidc_pending WHERE expires_at <= ?", (now,))
            c.execute("DELETE FROM oidc_pending WHERE state_hash IN (SELECT state_hash FROM oidc_pending "
                      "ORDER BY created_at DESC LIMIT -1 OFFSET ?)", (PENDING_MAX - 1,))
            c.execute("INSERT INTO oidc_pending(state_hash, nonce, code_verifier, purpose, user_id, binding_hash, "
                      "created_at, expires_at, return_to) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (sha256_hex(state), nonce, verifier, purpose,
                       principal.user_id if purpose == "link" else None, sha256_hex(binding), now,
                       now + PENDING_TTL_S, return_to if purpose == "login" else None))
        return url, binding

    def oidc_callback(self, params: dict, binding: str | None, principal: WebPrincipal | None,
                      old_token: str | None) -> CallbackResult:
        def fail(code: str, event_detail: str, user_id: str | None = None) -> CallbackResult:
            self.store.audit("oidc_callback", "fail", user_id, detail=f"{code}:{event_detail}"[:120])
            return CallbackResult(f"/login?error={code}")

        state = params.get("state")
        if not isinstance(state, str) or not state or len(state) > 256:
            return fail("sso_failed", "no_state")
        now = self.store.now()
        with self.store.tx() as c:           # single use: delete on first sight
            pending = c.execute("SELECT * FROM oidc_pending WHERE state_hash = ?", (sha256_hex(state),)).fetchone()
            if pending is not None:
                c.execute("DELETE FROM oidc_pending WHERE state_hash = ?", (pending["state_hash"],))
        if pending is None or pending["expires_at"] <= now:
            return fail("sso_expired", "unknown_state")
        if not binding or len(binding) > 128 or not secrets.compare_digest(sha256_hex(binding),
                                                                           pending["binding_hash"]):
            return fail("sso_failed", "binding")
        if self.oidc is None:
            return fail("sso_failed", "not_configured")
        if params.get("error"):
            return fail("sso_failed", "idp_error")
        code = params.get("code")
        if not isinstance(code, str) or not code or len(code) > 4096:
            return fail("sso_failed", "no_code")
        purpose = pending["purpose"]
        if purpose == "login" and self.mode == "local":
            return fail("sso_disabled", "mode_local")
        try:
            claims = self.oidc.exchange(code, pending["code_verifier"], pending["nonce"])
        except OidcError as exc:
            return fail("sso_failed", exc.reason)
        issuer, sub = self.s.oidc_issuer, claims["sub"]
        if purpose == "link":
            if principal is None or principal.user_id != pending["user_id"]:
                return fail("sso_failed", "link_session")
            with self.store.tx() as c:
                other = c.execute("SELECT user_id FROM oidc_identities WHERE issuer = ? AND subject = ?",
                                  (issuer, sub)).fetchone()
                if other is not None and other["user_id"] != principal.user_id:
                    self.store.audit("link", "fail", principal.user_id, detail="taken", conn=c)
                    return CallbackResult("/login?error=sso_failed")
                revoked = replace_identity(self.store, c, issuer, principal.user_id, sub, now, now)
                self.store.audit("link", "ok", principal.user_id,
                                 detail=f"relinked;oidc_sessions_revoked={revoked}" if revoked else None, conn=c)
            return CallbackResult("/settings/access?linked=1")
        with self.store.tx() as c:
            # Looked up in the same serialised transaction that creates the session, so a
            # callback for a subject that is being unlinked/relinked cannot slip a session in.
            row = c.execute("SELECT i.user_id, u.disabled FROM oidc_identities i JOIN users u ON u.id = i.user_id "
                            "WHERE i.issuer = ? AND i.subject = ?", (issuer, sub)).fetchone()
            if row is not None and not row["disabled"]:
                self.sessions.delete_token(c, old_token)
                c.execute("UPDATE oidc_identities SET verified_at = ? WHERE issuer = ? AND subject = ?",
                          (now, issuer, sub))
                c.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["user_id"]))
                token = self.sessions.create(c, row["user_id"], "oidc")
                self.store.audit("login", "ok", row["user_id"], detail="oidc", conn=c)
        if row is None:
            return fail("sso_not_registered", "unknown_identity")
        if row["disabled"]:
            return fail("sso_failed", "disabled", row["user_id"])
        return CallbackResult(pending["return_to"] or "/", token=token)
