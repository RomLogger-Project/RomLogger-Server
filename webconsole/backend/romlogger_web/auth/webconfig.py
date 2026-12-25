"""Settings the owner edits in the browser: SSO provider and display time zone (web_auth_v1.md §5).

They live in the auth store. A value set in the environment wins and is shown as fixed. The
OIDC client secret is encrypted with a key kept in a separate file next to the store, so a
copy of the database alone does not reveal it.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

from ..config import Settings, check_oidc
from .store import AuthStore

log = logging.getLogger("romlogger_web")
CALLBACK_PATH = "/api/auth/oidc/callback"


MESSAGES = {
    "invalid_request": "入力を確認してください",
    "https_required": "SSO を使うには、https のアドレスで Web Console を開いてください",
    "invalid_issuer": "Issuer は https:// で始まる URL を入力してください",
    "oidc_unreachable": "Issuer に接続できません。URL を確認してください",
    "oidc_issuer_mismatch": "Issuer の URL が接続先の設定と一致しません。末尾の / の有無も確認してください",
    "invalid_timezone": "タイムゾーンが不正です",
}


class ConfigError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code, self.message = code, MESSAGES[code]


def oidc_locked(base: Settings) -> bool:
    return base.oidc_configured


def tz_locked(base: Settings) -> bool:
    return base.display_tz_fixed


def _key_path(store: AuthStore) -> Path:
    return store.path.with_name("settings.key")


def _fernet(store: AuthStore, create: bool) -> Fernet:
    path = _key_path(store)
    if create and not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(path.read_bytes())


def effective(base: Settings, store: AuthStore) -> Settings:
    """``base`` completed with the stored values."""
    s = base
    tz = store.get_setting("display_tz")
    if tz and not tz_locked(base):
        s = replace(s, display_tz=tz)
    raw = store.get_setting("oidc")
    if raw and not oidc_locked(base):
        try:
            v = json.loads(raw)
            secret = _fernet(store, False).decrypt(v["secret"].encode()).decode() if v["secret"] else ""
            stored = replace(s, oidc_issuer=v["issuer"], oidc_client_id=v["client_id"],
                             oidc_redirect_uri=v["redirect_uri"], oidc_label=v["label"],
                             oidc_client_secret=secret)
            check_oidc(stored)
            s = stored
        except (ValueError, KeyError, OSError, InvalidToken) as exc:
            log.error("stored SSO settings cannot be used (%s); SSO is off", exc.__class__.__name__)
    return s


def check_tz(value) -> str:
    try:
        if not isinstance(value, str) or not value or len(value) > 64:
            raise ValueError
        ZoneInfo(value)
    except Exception:  # noqa: BLE001 - ValueError, ZoneInfoNotFoundError, OSError for odd keys
        raise ConfigError("invalid_timezone") from None
    return value


def candidate(current: Settings, body: dict, origin: str) -> Settings:
    """Settings with the SSO values of ``body``; raises ConfigError. Nothing is stored."""
    def text(key: str, limit: int) -> str:
        v = body.get(key)
        if not isinstance(v, str) or len(v) > limit:
            raise ConfigError("invalid_request")
        return v.strip()

    issuer, client_id = text("issuer", 500), text("client_id", 255)
    label = text("label", 40) or "SSO"
    if not issuer or not client_id:
        raise ConfigError("invalid_request")
    # An omitted secret keeps the saved one, but never sends it to a different provider.
    if body.get("client_secret") is None:
        same = issuer == current.oidc_issuer and client_id == current.oidc_client_id
        secret = current.oidc_client_secret if same else ""
    else:
        secret = text("client_secret", 1000)
    s = replace(current, oidc_issuer=issuer, oidc_client_id=client_id, oidc_client_secret=secret,
                oidc_redirect_uri=origin.rstrip("/") + CALLBACK_PATH, oidc_label=label)
    try:
        check_oidc(replace(s, oidc_issuer="https://idp.invalid"))
    except ValueError:
        raise ConfigError("https_required") from None
    try:
        check_oidc(s)
    except ValueError:
        raise ConfigError("invalid_issuer") from None
    return s


def save_oidc(store: AuthStore, conn, s: Settings) -> None:
    secret = s.oidc_client_secret
    store.set_setting(conn, "oidc", json.dumps({
        "issuer": s.oidc_issuer, "client_id": s.oidc_client_id, "redirect_uri": s.oidc_redirect_uri,
        "label": s.oidc_label,
        "secret": _fernet(store, True).encrypt(secret.encode()).decode() if secret else ""}))
