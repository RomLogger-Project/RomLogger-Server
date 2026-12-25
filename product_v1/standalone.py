"""First-start preparation for compose.poc.yaml (stand-alone installation without a .env file).

    python -m product_v1.standalone init-secrets   # as root, before the database starts
    python -m product_v1.standalone init-db        # once per `up`, as the database owner

``init-secrets`` creates every password and key once in the volume ``secrets`` and writes to
each service's own volume only the values that service needs, as a file of KEY=VALUE lines
that its start command reads. Existing secrets are never replaced; new ones are added when a
later version needs them. ``init-db`` migrates the schema and applies the database roles.
Nothing here prints a secret.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

MASTER = Path(os.environ.get("ROMLOGGER_SECRETS_DIR", "/secrets")) / "master.json"
SHARE = Path(os.environ.get("ROMLOGGER_SHARE_DIR", "/share"))      # one mounted volume per service
SERVICE_UID = 10001
NAMES = ("db_owner", "db_app", "db_mcp", "db_admin", "db_web", "enrollment", "read_cursor",
         "admin_internal_token", "admin_assertion_key", "mcp_web_client", "mcp_jwt_signing", "mcp_storage")
WEB_ROLE_SQL = Path(os.environ.get("ROMLOGGER_WEB_ROLE_SQL", "/setup/romlogger_web_role.sql"))


def _url(role: str, password: str) -> str:
    return f"postgresql://{role}:{password}@db:5432/romlogger"


def service_env(s: dict) -> dict[str, dict[str, str]]:
    return {
        "api": {"DATABASE_URL": _url("romlogger_app", s["db_app"]),
                "ROMLOGGER_ENROLLMENT_SECRET": s["enrollment"]},
        "admin": {"DATABASE_URL": _url("romlogger_admin", s["db_admin"]),
                  "ROMLOGGER_ADMIN_INTERNAL_TOKEN": s["admin_internal_token"],
                  "ROMLOGGER_ADMIN_WEB_ASSERTION_KEY": s["admin_assertion_key"],
                  "ROMLOGGER_ENROLLMENT_SECRET": s["enrollment"]},
        "web": {"WEB_DATABASE_URL": _url("romlogger_web", s["db_web"]),
                "WEB_ADMIN_INTERNAL_TOKEN": s["admin_internal_token"],
                "WEB_ADMIN_ASSERTION_KEY": s["admin_assertion_key"],
                "WEB_MCP_CLIENT_SECRET": s["mcp_web_client"]},
        "mcp": {"DATABASE_URL": _url("romlogger_mcp", s["db_mcp"]),
                "READ_CURSOR_SECRET": s["read_cursor"],
                "MCP_WEB_CLIENT_SECRET": s["mcp_web_client"],
                "MCP_JWT_SIGNING_KEY": s["mcp_jwt_signing"],
                "MCP_STORAGE_ENCRYPTION_KEY": s["mcp_storage"]},
    }


def _write(path: Path, text: str, mode: int, uid: int) -> None:
    """Replace atomically, so a reader never sees a partial file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chown(tmp, uid, uid)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def init_secrets() -> None:
    values = json.loads(MASTER.read_text()) if MASTER.exists() else {}
    missing = [n for n in NAMES if n not in values]
    if missing:
        values.update({n: secrets.token_urlsafe(32) for n in missing})
        # The owner of this file is the service user: init-db runs without root.
        _write(MASTER, json.dumps(values, indent=1) + "\n", 0o400, SERVICE_UID)
    for service, env in service_env(values).items():
        _write(SHARE / service / "env", "".join(f"{k}={v}\n" for k, v in env.items()), 0o400, SERVICE_UID)
    # Read by the postgres user of the database image, on a volume only that container mounts.
    _write(SHARE / "db" / "password", values["db_owner"], 0o444, SERVICE_UID)
    print(f"secrets ready ({len(missing)} created)")


def init_db() -> None:
    import psycopg
    from psycopg import sql

    values = json.loads(MASTER.read_text())
    os.environ.update(DATABASE_URL=_url("romlogger", values["db_owner"]),
                      ROMLOGGER_APP_DB_PASSWORD=values["db_app"], ROMLOGGER_MCP_DB_PASSWORD=values["db_mcp"],
                      ROMLOGGER_ADMIN_DB_PASSWORD=values["db_admin"])
    from . import db_roles, migrate

    for step in (lambda: migrate.main(["upgrade"]), lambda: migrate.main(["check"]), lambda: db_roles.main(["apply"])):
        if step():
            raise SystemExit(1)
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute(WEB_ROLE_SQL.read_text())
        db.execute(sql.SQL("ALTER ROLE romlogger_web PASSWORD {}").format(
            sql.Literal(db_roles.scram_verifier(values["db_web"]))))
    print("database ready")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m product_v1.standalone")
    p.add_argument("command", choices=("init-secrets", "init-db"))
    {"init-secrets": init_secrets, "init-db": init_db}[p.parse_args(argv).command]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
