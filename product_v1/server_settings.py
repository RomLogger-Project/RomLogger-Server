"""Settings of the running server that the owner changes in the Web Console.

Each setting has one source, in this order:

1. its environment variable, when set to a non-empty value (the Web Console then shows the
   setting as fixed by the server and refuses to change it),
2. the row in ``v1_server_settings`` written by the management API,
3. the default below.

Secrets do not belong here. Services read the values while running, so a change needs no
restart.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from . import store

CLAIM_ENV = "ROMLOGGER_ENABLE_COMMAND_CLAIM"
PLAN_ENV = "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"
GZIP_ENV = "ROMLOGGER_ANNOUNCE_GZIP"
PUBLIC_URL_ENV = "MCP_BASE_URL"

LOOPBACK = ("localhost", "127.0.0.1", "::1")
# AI applications that may finish the OAuth login, and where the login returns to.
AI_CLIENTS = {
    "chatgpt": ("https://chatgpt.com/connector_platform_oauth_redirect",
                "https://chatgpt.com/connector/oauth/*"),
    "claude": ("https://claude.ai/api/mcp/auth_callback",),
    # Applications on the user's own computer (Claude Code and similar).
    "local_apps": ("http://localhost:*", "http://127.0.0.1:*"),
}
DEFAULTS = {
    "public_url": "",
    "plan_delivery": False,
    "announce_gzip": True,
    "ai_enabled": True,
    "ai_clients": ["chatgpt", "claude"],
}
# A server whose MCP is configured by environment variables has all of its MCP settings there.
ENV = {"public_url": (PUBLIC_URL_ENV,), "ai_enabled": (PUBLIC_URL_ENV,), "ai_clients": (PUBLIC_URL_ENV,),
       "plan_delivery": (CLAIM_ENV, PLAN_ENV), "announce_gzip": (GZIP_ENV,)}
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9.-]*[a-z0-9])?$|^[0-9a-f:]+$")


class SettingError(ValueError):
    def __init__(self, code: str, key: str):
        self.code, self.key = code, key
        super().__init__(f"{key}: {code}")


def public_url(value) -> str:
    """Normalised origin (``https://host[:port]``), or "" to clear it. Plain http only for this computer."""
    if not isinstance(value, str) or len(value) > 300:
        raise SettingError("invalid_public_url", "public_url")
    value = value.strip().rstrip("/")
    if not value:
        return ""
    try:
        u = urlsplit(value)
        host, port = u.hostname or "", u.port
    except ValueError:
        raise SettingError("invalid_public_url", "public_url") from None
    if u.path or u.query or u.fragment or u.username or u.password or not _HOST.match(host):
        raise SettingError("invalid_public_url", "public_url")
    if u.scheme != "https" and not (u.scheme == "http" and host in LOOPBACK):
        raise SettingError("public_url_needs_https", "public_url")
    netloc = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{netloc}" + (f":{port}" if port else "")


def _clean(key: str, value):
    if key == "public_url":
        return public_url(value)
    if key == "ai_clients":
        if not isinstance(value, list) or any(v not in AI_CLIENTS for v in value):
            raise SettingError("invalid_value", key)
        return [k for k in AI_CLIENTS if k in value]
    if key not in DEFAULTS:
        raise SettingError("unknown_setting", key)
    if not isinstance(value, bool):
        raise SettingError("invalid_value", key)
    return value


def locked(key: str) -> bool:
    """Is the setting fixed by an environment variable?"""
    return any(os.environ.get(name, "").strip() for name in ENV.get(key, ()))


def load(db) -> dict:
    """Stored values over the defaults (environment not considered)."""
    rows = db.execute("SELECT key, value FROM v1_server_settings").fetchall()
    return {**DEFAULTS, **{r["key"]: r["value"] for r in rows if r["key"] in DEFAULTS}}


def view(db) -> dict:
    """Values in effect and which of them are fixed by the server's environment."""
    values = load(db)
    if locked("plan_delivery"):
        values["plan_delivery"] = delivery_enabled(db)
    if locked("announce_gzip"):
        values["announce_gzip"] = _env_gzip()
    if locked("public_url"):
        values["public_url"] = os.environ[PUBLIC_URL_ENV].strip().rstrip("/")
    return {"values": values, "locked": sorted(k for k in DEFAULTS if locked(k))}


def save(db, changes: dict) -> None:
    clean = {k: _clean(k, v) for k, v in changes.items()}
    for key in clean:
        if locked(key):
            raise SettingError("setting_locked", key)
    for key, value in clean.items():
        db.execute("""INSERT INTO v1_server_settings(key, value) VALUES (%s, %s)
                      ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now()""",
                   (key, Jsonb(value)))


# ---------------------------------------------------------------- readers

def _delivery_flag(env_name: str, db=None) -> bool:
    raw = os.environ.get(env_name, "")
    if raw.strip():
        return raw == "true"
    if db is None:
        with store.connect() as conn:
            return _delivery_flag(env_name, conn)
    row = db.execute("SELECT value FROM v1_server_settings WHERE key = 'plan_delivery'").fetchone()
    return row is not None and row["value"] is True


def claim_enabled(db=None) -> bool:
    return _delivery_flag(CLAIM_ENV, db)


def plan_flag(db=None) -> bool:
    return _delivery_flag(PLAN_ENV, db)


def delivery_enabled(db=None) -> bool:
    """May changes be sent to permitted devices at all?"""
    return claim_enabled(db) and plan_flag(db)


def _env_gzip() -> bool:
    return os.environ.get(GZIP_ENV, "").strip().lower() == "true"


GZIP_TTL_S = 10.0
_gzip: tuple[float, bool] | None = None


def announce_gzip() -> bool:
    """Read for every telemetry answer, so the stored value is kept for a few seconds."""
    global _gzip
    if locked("announce_gzip"):
        return _env_gzip()
    now = time.monotonic()
    if _gzip is None or now >= _gzip[0]:
        try:
            with store.connect() as db:
                value = load(db)["announce_gzip"] is True
        except Exception:  # noqa: BLE001 - the answer itself must not fail because of this hint
            value = _gzip[1] if _gzip else DEFAULTS["announce_gzip"]
        _gzip = (now + GZIP_TTL_S, value)
    return _gzip[1]
