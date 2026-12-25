"""Environment-only configuration for the product MCP service (fail closed).

Secrets are injected via environment variables (or a container secret store
that populates them). Nothing here has an insecure default: a missing secret
or an http:// public URL stops the process at start-up instead of silently
running unauthenticated.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse

# Documented ChatGPT connector redirect URIs (OpenAI Apps SDK auth docs; S3-A §2).
CHATGPT_REDIRECTS = (
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://chatgpt.com/connector/oauth/*",
)

SCOPE_READ = "telemetry.read"
SCOPE_PLAN = "plan.draft"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class ConfigError(RuntimeError):
    pass


def _req(env, name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _bool(env, name: str) -> bool:
    return env.get(name, "").strip().lower() in {"1", "true", "yes"}


def _int(env, name: str, default: int, lo: int, hi: int) -> int:
    raw = env.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value


@dataclass(frozen=True)
class Settings:
    base_url: str                     # public https origin the MCP client sees, without /mcp
    provider: str                     # "local" (accounts of the Web Console) | "entra" | "oidc" (tests)
    jwt_signing_key: str              # signs the MCP-facing tokens; must survive restarts
    storage_dir: str                  # persistent OAuth client/token store (Docker volume)
    storage_encryption_key: str       # Fernet key material for the store at rest
    backend: str                      # "product" (PostgreSQL read model) | "mock" (synthetic only)
    grants: str                       # "db" (0007_mcp_authz) | "static" (tests only)
    database_url: str | None
    static_grants_json: str | None
    upstream: dict = field(repr=False, default_factory=dict)
    allowed_redirects: tuple[str, ...] = CHATGPT_REDIRECTS
    access_token_ttl: int = 3600
    client_registration_ttl: int = 7 * 86400
    enable_cimd: bool = False
    max_response_bytes: int = 1024 * 1024
    host: str = "127.0.0.1"
    port: int = 8090
    path: str = "/mcp"

    @property
    def resource_url(self) -> str:
        return self.base_url.rstrip("/") + self.path


def load(env=None) -> Settings:
    env = os.environ if env is None else env
    base_url = _req(env, "MCP_BASE_URL").rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme != "https":
        # Plain http is accepted ONLY for loopback tests and must be explicit.
        if not (parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS
                and _bool(env, "MCP_ALLOW_INSECURE_LOOPBACK")):
            raise ConfigError("MCP_BASE_URL must be https (loopback http needs MCP_ALLOW_INSECURE_LOOPBACK=1)")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ConfigError("MCP_BASE_URL must be an origin without path")

    provider = env.get("MCP_AUTH_PROVIDER", "entra").strip()
    if provider == "entra":
        tenant = _req(env, "MCP_ENTRA_TENANT_ID")
        if tenant.lower() in {"common", "organizations", "consumers"}:
            raise ConfigError("MCP_ENTRA_TENANT_ID must be a single tenant GUID")
        upstream = {
            "tenant_id": tenant,
            "client_id": _req(env, "MCP_ENTRA_CLIENT_ID"),
            "client_secret": _req(env, "MCP_ENTRA_CLIENT_SECRET"),
            "identifier_uri": env.get("MCP_ENTRA_IDENTIFIER_URI", "").strip() or None,
        }
    elif provider == "oidc":
        # Generic OIDC verifies the upstream id_token (aud = our client_id), not an access token
        # bound to this resource/scope. Test and vetted-compatible IdPs only; never the default.
        if not _bool(env, "MCP_ALLOW_OIDC_TEST_PROVIDER"):
            raise ConfigError("MCP_AUTH_PROVIDER=oidc is for tests/compatible IdPs only and needs "
                              "MCP_ALLOW_OIDC_TEST_PROVIDER=1")
        config_url = _req(env, "MCP_OIDC_CONFIG_URL")
        cu = urlparse(config_url)
        if cu.scheme != "https" and not (cu.hostname in LOCAL_HOSTS and _bool(env, "MCP_ALLOW_INSECURE_LOOPBACK")):
            raise ConfigError("MCP_OIDC_CONFIG_URL must be https")
        upstream = {
            "config_url": config_url,
            "client_id": _req(env, "MCP_OIDC_CLIENT_ID"),
            "client_secret": _req(env, "MCP_OIDC_CLIENT_SECRET"),
        }
    elif provider == "local":
        # The Web Console of the same installation logs the user in. It is reached directly on
        # the internal network; only the login page is opened by the browser on the public URL.
        web = _req(env, "MCP_WEB_URL").rstrip("/")
        if urlparse(web).scheme not in ("http", "https"):
            raise ConfigError("MCP_WEB_URL must be an http(s) URL on the internal network")
        secret = _req(env, "MCP_WEB_CLIENT_SECRET")
        if len(secret) < 32:
            raise ConfigError("MCP_WEB_CLIENT_SECRET needs >= 32 characters")
        upstream = {"web_url": web, "client_secret": secret}
    else:
        raise ConfigError("MCP_AUTH_PROVIDER must be local, entra or oidc")

    signing = _req(env, "MCP_JWT_SIGNING_KEY")
    enc = _req(env, "MCP_STORAGE_ENCRYPTION_KEY")
    if len(signing) < 32 or len(enc) < 32:
        raise ConfigError("MCP_JWT_SIGNING_KEY and MCP_STORAGE_ENCRYPTION_KEY need >= 32 characters")

    backend = env.get("MCP_BACKEND", "product").strip()
    if backend not in {"product", "mock"}:
        raise ConfigError("MCP_BACKEND must be product or mock")
    grants = env.get("MCP_GRANTS", "db").strip()
    if grants not in {"db", "static"}:
        raise ConfigError("MCP_GRANTS must be db or static")
    database_url = env.get("DATABASE_URL", "").strip() or None
    if (backend == "product" or grants == "db") and not database_url:
        raise ConfigError("DATABASE_URL is required for MCP_BACKEND=product or MCP_GRANTS=db")
    static = env.get("MCP_STATIC_GRANTS_JSON", "").strip() or None
    if grants == "static":
        if not _bool(env, "MCP_ALLOW_STATIC_GRANTS"):
            raise ConfigError("MCP_GRANTS=static is test-only and needs MCP_ALLOW_STATIC_GRANTS=1")
        if not static:
            raise ConfigError("MCP_STATIC_GRANTS_JSON is required for MCP_GRANTS=static")

    redirects = tuple(x.strip() for x in env.get("MCP_ALLOWED_REDIRECTS", "").split(",") if x.strip())
    for r in redirects:
        ru = urlparse(r)
        if ru.scheme != "https" and not (ru.scheme == "http" and ru.hostname in LOCAL_HOSTS
                                         and _bool(env, "MCP_ALLOW_INSECURE_LOOPBACK")):
            raise ConfigError("MCP_ALLOWED_REDIRECTS entries must be https")

    return Settings(
        base_url=base_url, provider=provider, jwt_signing_key=signing,
        storage_dir=_req(env, "MCP_STORAGE_DIR"), storage_encryption_key=enc,
        backend=backend, grants=grants, database_url=database_url, static_grants_json=static,
        upstream=upstream, allowed_redirects=redirects or CHATGPT_REDIRECTS,
        access_token_ttl=_int(env, "MCP_ACCESS_TOKEN_TTL", 3600, 1, 86400),
        client_registration_ttl=_int(env, "MCP_CLIENT_REGISTRATION_TTL", 7 * 86400, 1, 90 * 86400),
        enable_cimd=_bool(env, "MCP_ENABLE_CIMD"),
        max_response_bytes=_int(env, "MCP_MAX_RESPONSE_BYTES", 1024 * 1024, 4096, 4 * 1024 * 1024),
        host=env.get("MCP_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_int(env, "MCP_PORT", 8090, 1, 65535),
    )
