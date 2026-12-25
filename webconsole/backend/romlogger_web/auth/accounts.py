"""First owner in the browser and user management by an owner (contract §4.5)."""
from __future__ import annotations

import hmac
import re
import secrets

from . import passwords
from .principal import WebPrincipal
from .service import AuthError, AuthService, hash_or_busy
from .sessions import Session
from .store import AuthStoreError

ROLES = ("owner", "viewer")
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 32 characters without I O 0 1


def new_setup_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(10))      # 50 bits
    return raw[:5] + "-" + raw[5:]


class Accounts:
    def __init__(self, auth: AuthService):
        self.auth, self.store = auth, auth.store
        self.code = new_setup_code() if auth.s.browser_setup and not self.store.has_owner() else None

    @property
    def setup_open(self) -> bool:
        return self.code is not None and not self.store.has_owner()

    # ------------------------------------------------------------- first owner
    def setup(self, code, username, password) -> tuple[str, Session]:
        given = re.sub(r"[^A-Z0-9]", "", code.upper()) if isinstance(code, str) and len(code) <= 64 else ""
        if not self.setup_open:
            raise AuthError(409, "already_set_up", "初期設定は完了しています")
        if not hmac.compare_digest(given.encode(), self.code.replace("-", "").encode()):
            self.store.audit("setup", "fail")
            raise AuthError(403, "invalid_setup_code", "確認コードが違います")
        norm = self._username(username)
        password_hash = self._new_password(password)
        try:
            uid = self.store.create_user(norm, norm, "owner", password_hash, only_first_owner=True)
        except AuthStoreError:
            raise AuthError(409, "already_set_up", "初期設定は完了しています") from None
        self.code = None
        with self.store.tx() as c:
            c.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (self.store.now(), uid))
            token = self.auth.sessions.create(c, uid, "local")
            self.store.audit("setup", "ok", uid, conn=c)
        return token, self.auth.sessions.lookup(token)

    # ------------------------------------------------------------- by an owner
    @staticmethod
    def _username(username) -> str:
        norm = passwords.normalize_username(username) if isinstance(username, str) and len(username) <= 256 else ""
        if not passwords.valid_username(norm):
            raise AuthError(422, "invalid_username", "ユーザー名は半角英数字と . _ @ - で64文字までにしてください")
        return norm

    @staticmethod
    def _new_password(password) -> str:
        err = passwords.policy_error(password)
        if err:
            raise AuthError(422, "weak_password", err)
        return hash_or_busy(password)

    def _other(self, user_id, actor: WebPrincipal):
        """The target user. The operator is always an enabled owner and cannot change
        their own account here, so at least one owner always remains."""
        row = self.store.user_by_id(user_id) if isinstance(user_id, str) else None
        if row is None:
            raise AuthError(404, "not_found", "利用者が見つかりません")
        if row["id"] == actor.user_id:
            raise AuthError(409, "own_account", "自分のアカウントはここでは変更できません")
        return row

    def create(self, body: dict, actor: WebPrincipal) -> None:
        norm, role = self._username(body.get("username")), body.get("role")
        if role not in ROLES:
            raise AuthError(422, "invalid_request", "role は owner / viewer のいずれかです")
        try:
            uid = self.store.create_user(norm, norm, role, self._new_password(body.get("password")))
        except AuthStoreError:
            raise AuthError(409, "username_taken", "このユーザー名は使われています") from None
        self.store.audit("user_create", "ok", actor.user_id, detail=f"{role}:{uid[:8]}")

    def reset_password(self, body: dict, actor: WebPrincipal) -> None:
        row = self._other(body.get("user_id"), actor)
        password_hash = self._new_password(body.get("password"))
        with self.store.tx() as c:
            c.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                      (password_hash, self.store.now(), row["id"]))
            self.store.end_logins(c, row["id"])
            self.auth.limiter.clear_user(c, row["username_norm"])
            self.store.audit("user_reset_password", "ok", actor.user_id, detail=row["id"][:8], conn=c)

    def update(self, body: dict, actor: WebPrincipal) -> None:
        """Change the role and/or enable/disable."""
        row = self._other(body.get("user_id"), actor)
        role, disabled = body.get("role", row["role"]), body.get("disabled", bool(row["disabled"]))
        if role not in ROLES or not isinstance(disabled, bool):
            raise AuthError(422, "invalid_request", "role と disabled を確認してください")
        with self.store.tx() as c:
            c.execute("UPDATE users SET role = ?, disabled = ?, updated_at = ? WHERE id = ?",
                      (role, int(disabled), self.store.now(), row["id"]))
            if disabled:
                self.store.end_logins(c, row["id"])
            self.store.audit("user_update", "ok", actor.user_id,
                             detail=f"{row['id'][:8]} role={role} disabled={int(disabled)}", conn=c)
