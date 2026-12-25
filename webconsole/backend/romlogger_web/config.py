"""Runtime settings, read once from the environment.

Only ``WEB_DATABASE_URL`` is required. It must be a connection for the dedicated
read role (``romlogger_web``); the app checks the role's privileges itself and
refuses to serve data if the role can write or can read secrets (fail closed).
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Alembic heads of zawa356/RomRaiderServer whose read contract was verified.
KNOWN_SCHEMA_VERSIONS = ("0008_device_enrollment", "0009_admin_audit",
                         "0010_command_resolutions",
                         "0011_display_requests",
                         "0012_logger_definitions",
                         "0013_recording_requests",
                         "0014_latest_values",
                         "0016_server_settings",
                         "0017_value_buckets")  # 0009: W3-A admin audit, 0010: M3 #144, 0011: S12 #94, 0012: definition XML, 0013: recording start, 0014: latest values, 0016: server settings, 0017: ten-second summaries (none readable by web)


def _int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    value = int(raw)
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return value


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    if raw.lower() in ("1", "true", "yes", "on"):
        return True
    if raw.lower() in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true/false")


@dataclass(frozen=True)
class Settings:
    database_url: str | None
    display_tz: str = "Asia/Tokyo"
    display_tz_fixed: bool = False          # set in the environment: not editable in the browser
    schema_versions: tuple[str, ...] = KNOWN_SCHEMA_VERSIONS
    statement_timeout_ms: int = 5000
    pool_max: int = 4
    series_max_params: int = 8
    series_max_span_hours: int = 24
    series_max_points: int = 4000
    series_break_seconds: int = 5
    runs_max_days: int = 92
    export_max_rows: int = 5_000_000
    export_max_span_days: int = 31
    trip_max_points: int = 200_000
    trip_track_max_points: int = 3000
    gnss_break_seconds: int = 10
    gnss_max_accuracy_m: int = 50
    gnss_max_speed_mps: int = 90
    # Cloudflare Access JWT verification (defence in depth). Both empty = off;
    # in production the Access application + Tunnel "Protect with Access" is
    # the primary control (docs/ops/cloudflare-access.md).
    access_team_domain: str = ""
    access_aud: str = ""
    static_dir: str | None = None
    # Management API (W3/W4): internal URL of product_v1.admin_api; empty = management off.
    admin_api_url: str = ""
    admin_internal_token: str = ""
    # W6-C: HS256 key for the short-lived owner assertion sent to the admin API
    # (docs/interfaces/web_auth_v1.md §6); same value as ROMLOGGER_ADMIN_WEB_ASSERTION_KEY.
    admin_assertion_key: str = ""
    admin_timeout_s: float = 10.0
    # Web authentication (docs/interfaces/web_auth_v1.md). The auth store is a
    # Web-only SQLite file; it is created if missing and never re-initialised.
    auth_db_path: str = "/data/auth.sqlite3"
    cookie_secure: bool = True              # false = isolated loopback tests only
    cookie_auto: bool = False               # decide per request (compose.yaml: http until a domain exists)
    browser_setup: bool = False             # create the first owner in the browser with a code from the log
    # Shared with the product MCP server (MCP_WEB_CLIENT_SECRET): AI applications log in with
    # the accounts of this Web Console (auth/ai_login.py). Empty = off.
    mcp_client_secret: str = ""
    public_origin: str = ""                 # exact Origin for POSTs; empty = same as Host
    session_max_hours: int = 12
    session_idle_minutes: int = 120
    # Real client address for the login limiter (W6 review P1-2): only when the TCP peer is
    # one of these proxies (IPs/CIDRs) and sends this header (e.g. CF-Connecting-IP,
    # X-Forwarded-For). Empty = use the TCP peer (shared by everyone behind an entrance).
    trusted_proxies: tuple = ()
    client_ip_header: str = ""
    # Generic OIDC SSO (optional). All four of issuer/client_id/redirect_uri set = configured.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid profile"
    oidc_label: str = "SSO"
    oidc_ca_file: str = ""
    oidc_allow_insecure_loopback: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def oidc_configured(self) -> bool:
        return bool(self.oidc_issuer and self.oidc_client_id and self.oidc_redirect_uri)

    @property
    def access_enabled(self) -> bool:
        return bool(self.access_team_domain and self.access_aud)


def load() -> Settings:
    tz = os.environ.get("WEB_DISPLAY_TZ", "").strip()
    tz_fixed, tz = bool(tz), tz or "Asia/Tokyo"
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("WEB_DISPLAY_TZ is not a valid IANA time zone") from None
    versions = tuple(v.strip() for v in os.environ.get(
        "WEB_SCHEMA_VERSIONS", ",".join(KNOWN_SCHEMA_VERSIONS)).split(",") if v.strip())
    team = os.environ.get("WEB_ACCESS_TEAM_DOMAIN", "").strip()
    aud = os.environ.get("WEB_ACCESS_AUD", "").strip()
    if bool(team) != bool(aud):
        raise ValueError("WEB_ACCESS_TEAM_DOMAIN and WEB_ACCESS_AUD must be set together")
    if team and not team.startswith("https://"):
        raise ValueError("WEB_ACCESS_TEAM_DOMAIN must start with https://")
    return Settings(
        database_url=os.environ.get("WEB_DATABASE_URL") or None,
        display_tz=tz,
        display_tz_fixed=tz_fixed,
        schema_versions=versions,
        statement_timeout_ms=_int("WEB_STATEMENT_TIMEOUT_MS", 5000, 500, 30000),
        pool_max=_int("WEB_DB_POOL_MAX", 4, 1, 10),
        series_max_params=_int("WEB_SERIES_MAX_PARAMS", 8, 1, 16),
        series_max_span_hours=_int("WEB_SERIES_MAX_SPAN_HOURS", 24, 1, 168),
        series_max_points=_int("WEB_SERIES_MAX_POINTS", 4000, 200, 20000),
        runs_max_days=_int("WEB_RUNS_MAX_DAYS", 92, 1, 400),
        export_max_rows=_int("WEB_EXPORT_MAX_ROWS", 5_000_000, 1000, 50_000_000),
        export_max_span_days=_int("WEB_EXPORT_MAX_SPAN_DAYS", 31, 1, 366),
        trip_max_points=_int("WEB_TRIP_MAX_POINTS", 200_000, 1000, 1_000_000),
        gnss_break_seconds=_int("WEB_GNSS_BREAK_SECONDS", 10, 1, 600),
        gnss_max_accuracy_m=_int("WEB_GNSS_MAX_ACCURACY_M", 50, 1, 1000),
        access_team_domain=team.rstrip("/"),
        access_aud=aud,
        static_dir=os.environ.get("WEB_STATIC_DIR") or None,
        **_admin_env(),
        **auth_env(),
    )


def _admin_env() -> dict:
    url = os.environ.get("WEB_ADMIN_API_URL", "").strip().rstrip("/")
    token = os.environ.get("WEB_ADMIN_INTERNAL_TOKEN", "")
    key = os.environ.get("WEB_ADMIN_ASSERTION_KEY", "")
    if not url:
        return {}
    if not url.startswith(("http://", "https://")):
        raise ValueError("WEB_ADMIN_API_URL must be an http(s) URL on the internal network")
    if len(token.encode()) < 32:
        raise ValueError("WEB_ADMIN_INTERNAL_TOKEN (>= 32 bytes) is required with WEB_ADMIN_API_URL")
    if len(key.encode()) < 32:
        raise ValueError("WEB_ADMIN_ASSERTION_KEY (>= 32 bytes) is required with WEB_ADMIN_API_URL")
    if key == token:
        raise ValueError("WEB_ADMIN_ASSERTION_KEY must differ from WEB_ADMIN_INTERNAL_TOKEN")
    return {"admin_api_url": url, "admin_internal_token": token, "admin_assertion_key": key}


_LOOPBACK_NAMES = ("localhost",)


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_oidc(s: "Settings") -> None:
    """Raise ValueError when the OIDC settings are partial or unsafe (contract §5)."""
    from urllib.parse import urlsplit
    parts = (s.oidc_issuer, s.oidc_client_id, s.oidc_redirect_uri)
    if not any(parts) and not s.oidc_client_secret:
        return
    if not all(parts):
        raise ValueError("WEB_OIDC_ISSUER, WEB_OIDC_CLIENT_ID and WEB_OIDC_REDIRECT_URI must be set together")
    for name, url, suffix in (("WEB_OIDC_ISSUER", s.oidc_issuer, None),
                              ("WEB_OIDC_REDIRECT_URI", s.oidc_redirect_uri, "/api/auth/oidc/callback")):
        u = urlsplit(url)
        if u.username or u.password or u.query or u.fragment or not u.hostname:
            raise ValueError(f"{name} must be a plain https URL")
        if u.scheme != "https":
            if not (u.scheme == "http" and s.oidc_allow_insecure_loopback and is_loopback_host(u.hostname)):
                raise ValueError(f"{name} must use https")
        if suffix and not u.path.endswith(suffix):
            raise ValueError(f"{name} must end with {suffix}")
    if "openid" not in s.oidc_scopes.split():
        raise ValueError("WEB_OIDC_SCOPES must include openid")
    if not 1 <= len(s.oidc_label) <= 40:
        raise ValueError("WEB_OIDC_LABEL must be 1-40 characters")


def _networks(name: str) -> tuple:
    out = []
    for item in os.environ.get(name, "").split(","):
        if item.strip():
            try:
                out.append(ipaddress.ip_network(item.strip(), strict=False))
            except ValueError:
                raise ValueError(f"{name}: not an IP address or CIDR: {item.strip()!r}") from None
    return tuple(out)


def auth_env() -> dict:
    """Auth settings from the environment (also used by the auth CLI)."""
    secret = os.environ.get("WEB_OIDC_CLIENT_SECRET", "")
    secret_file = os.environ.get("WEB_OIDC_CLIENT_SECRET_FILE", "").strip()
    if secret and secret_file:
        raise ValueError("set only one of WEB_OIDC_CLIENT_SECRET and WEB_OIDC_CLIENT_SECRET_FILE")
    if secret_file:
        with open(secret_file, encoding="utf-8") as f:
            secret = f.read().strip()
        if not secret:
            raise ValueError("WEB_OIDC_CLIENT_SECRET_FILE is empty")
    origin = os.environ.get("WEB_PUBLIC_ORIGIN", "").strip().rstrip("/")
    if origin and not origin.startswith(("https://", "http://")):
        raise ValueError("WEB_PUBLIC_ORIGIN must be an origin like https://web.example")
    cookie_auto = os.environ.get("WEB_COOKIE_SECURE", "").strip().lower() == "auto"
    setup = os.environ.get("WEB_SETUP", "").strip().lower() or "cli"
    if setup not in ("cli", "browser"):
        raise ValueError("WEB_SETUP must be cli or browser")
    mcp_secret = os.environ.get("WEB_MCP_CLIENT_SECRET", "")
    if mcp_secret and len(mcp_secret) < 32:
        raise ValueError("WEB_MCP_CLIENT_SECRET needs >= 32 characters")
    values = dict(
        auth_db_path=os.environ.get("WEB_AUTH_DB_PATH", "").strip() or "/data/auth.sqlite3",
        cookie_secure=cookie_auto or _bool("WEB_COOKIE_SECURE", True),
        cookie_auto=cookie_auto,
        browser_setup=setup == "browser",
        mcp_client_secret=mcp_secret,
        public_origin=origin,
        session_max_hours=_int("WEB_SESSION_MAX_HOURS", 12, 1, 720),
        session_idle_minutes=_int("WEB_SESSION_IDLE_MINUTES", 120, 5, 43200),
        trusted_proxies=_networks("WEB_TRUSTED_PROXIES"),
        client_ip_header=os.environ.get("WEB_CLIENT_IP_HEADER", "").strip().lower(),
        # Kept byte-exact: some IdPs' issuer ends with "/" and iss is compared exactly.
        oidc_issuer=os.environ.get("WEB_OIDC_ISSUER", "").strip(),
        oidc_client_id=os.environ.get("WEB_OIDC_CLIENT_ID", "").strip(),
        oidc_client_secret=secret,
        oidc_redirect_uri=os.environ.get("WEB_OIDC_REDIRECT_URI", "").strip(),
        oidc_scopes=" ".join(os.environ.get("WEB_OIDC_SCOPES", "openid profile").split()),
        oidc_label=os.environ.get("WEB_OIDC_LABEL", "").strip() or "SSO",
        oidc_ca_file=os.environ.get("WEB_OIDC_CA_FILE", "").strip(),
        oidc_allow_insecure_loopback=_bool("WEB_OIDC_ALLOW_INSECURE_LOOPBACK", False),
    )
    check_oidc(Settings(database_url=None, **values))
    return values
