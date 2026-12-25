"""Least-privilege PostgreSQL roles for the product runtime (S5-B).

Three kinds of connection, one database:

* **owner** (``DATABASE_URL`` of this command, migrations and admin CLIs) — owns the
  ``v1_`` tables. In the production Compose example this is the bootstrap role of the
  PostgreSQL container. It is never given to ``api-v1`` or ``product-mcp``.
* **app** (``api-v1``) — device ingest, capabilities, command claim/report, and the
  anonymous pairing-code exchange (#101: INSERT into ``v1_devices``, consume a code,
  count attempts; residual risk in docs/ops/device_enrollment.md). No DDL,
  no DELETE/TRUNCATE, no write to plan approval or MCP grant tables, no PoC tables.
* **mcp** (``product-mcp``) — read model + MCP grant lookup + plan draft insert + the direct
  measurement change of M3.1 #154 (record the request, make it current, queue one command,
  cancel a waiting one) and the display requests of S12 #94. Never reads ``v1_devices.token_sha256`` (``COLUMN_SELECT``), cannot
  permit a device, change an approval's expiry or revocation, change grants or edit a
  command's content; no DDL, no PoC tables. (Its INSERT/status grants are wider than what
  its code does: only ``measurement.direct`` uses them.)
* **admin** (optional management API for the Web Console, W3/W4 #129/#128) —
  vehicles (create/rename/remove/restore), pairing-code issue/revoke, device revocation, plan
  draft/approve/reject/revoke/simulated issue, append-only ``v1_admin_audit`` INSERT.
  Never reads ``v1_devices.token_sha256`` or ``v1_enrollment_codes.code_hmac``
  (column-level SELECT, ``COLUMN_SELECT``), no DDL, no PoC tables. Since 0016 it also edits
  the server settings and who may use the vehicle data through an AI (MCP grants).
  Managed only when ``ROMLOGGER_ADMIN_DB_PASSWORD`` is set or the role already exists,
  so deployments without the management API keep exactly the app/mcp behaviour.

``apply`` (idempotent, one transaction) creates/updates both login roles, revokes
everything they hold on tables/sequences in ``public`` and re-grants the explicit
policy below. Run it after every ``product_v1.migrate upgrade``: a ``v1_`` table that
the policy does not classify aborts ``apply`` (fail closed) instead of being silently
left without, or with too many, privileges. ``check`` compares the live grants with
the policy without changing anything (exit 1 on any difference): role attributes and
membership, table-level privileges, effective column privileges (SELECT/INSERT/UPDATE/
REFERENCES on every column of every public table, so a stray per-column grant is caught)
and sequence privileges.

Passwords come only from ``ROMLOGGER_APP_DB_PASSWORD`` / ``ROMLOGGER_MCP_DB_PASSWORD`` /
``ROMLOGGER_ADMIN_DB_PASSWORD`` (URL-safe, 24+ characters) and are never printed. Output is JSON without secrets.

UPDATE is only granted per column (``COLUMN_UPDATE``): the app role may update exactly
the columns the runtime code updates. SELECT ... FOR UPDATE needs UPDATE on at least
one column, so both runtime roles also get UPDATE on ``v1_vehicles.created_at`` only
(metadata, residual risk recorded in docs/ops/production_readiness.md).

Passwords are sent to the server as a client-side SCRAM-SHA-256 verifier, never as
plaintext, so ``ALTER ROLE`` statements that reach the server log (log_statement=ddl/all)
do not reveal them.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys

import psycopg
from psycopg import sql

DEFAULT_APP_ROLE = "romlogger_app"
DEFAULT_MCP_ROLE = "romlogger_mcp"
DEFAULT_ADMIN_ROLE = "romlogger_admin"
APP_PASSWORD_ENV = "ROMLOGGER_APP_DB_PASSWORD"
MCP_PASSWORD_ENV = "ROMLOGGER_MCP_DB_PASSWORD"
ADMIN_PASSWORD_ENV = "ROMLOGGER_ADMIN_DB_PASSWORD"
KINDS = ("app", "mcp", "admin")

LOCK_COLUMN = ("created_at",)  # column UPDATE that only enables SELECT ... FOR UPDATE
R, RI, I, D = ("SELECT",), ("SELECT", "INSERT"), ("INSERT",), ("DELETE",)
RID = ("SELECT", "INSERT", "DELETE")

# table -> (app, mcp, admin) privileges, table-level. Empty tuple = no table-level access
# (column-level SELECT may still be granted by COLUMN_SELECT). UPDATE is never granted
# table-wide: see COLUMN_UPDATE.
POLICY: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {
    "v1_alembic_version":       (R,   R,   R),
    "v1_vehicles":              (R,   R,   RI),   # admin: create; rename/remove via COLUMN_UPDATE
    "v1_devices":               (RI,  (),  ()),   # RI: #101 exchange; admin: COLUMN_SELECT
    "v1_profile_revisions":     (RI,  R,   R),
    "v1_runs":                  (RI,  R,   R),
    "v1_segments":              (RI,  R,   ()),
    "v1_ingest_clock":          (RI,  R,   ()),
    "v1_records":               (RI,  R,   R),    # admin: last received, plan observation check
    "v1_values":                (RI,  R,   R),
    "v1_latest_values":         (RI,  R,   ()),   # 0014: ingest upsert via COLUMN_UPDATE
    "v1_value_buckets":         (RI,  R,   ()),   # 0020: ingest upsert via COLUMN_UPDATE
    "v1_segment_summary":       (RI,  R,   ()),   # 0021: ingest upsert via COLUMN_UPDATE
    "v1_device_status":         (RI,  R,   R),
    "v1_capability_snapshots":  (RI,  R,   R),
    "v1_capability_parameters": (RI,  R,   R),
    "v1_command_requests":      (R,   RI,  RI),   # mcp: direct change (M3.1); admin: W4
    "v1_command_reports":       (RI,  R,   R),
    "v1_reconciliations":       (RI,  (),  ()),
    "v1_tasks":                 (R,   RI,  RI),
    "v1_approval_scopes":       (R,   RI,  RI),
    "v1_measurement_plans":     (R,   RI,  RI),
    "v1_plan_revisions":        (R,   RI,  RI),
    "v1_plan_decisions":        (R,   RI,  RI),
    "v1_vehicle_access":        ((),  R,   RID),  # 0019: who may use which vehicle; admin edits
    "v1_mcp_subjects":          ((),  R,   RI),   # admin: AI access screen (ai_access.py)
    "v1_mcp_role_grants":       ((),  R,   RID),
    "v1_mcp_vehicle_grants":    ((),  R,   RID),
    "v1_mcp_grant_audit":       ((),  (),  I),
    "v1_server_settings":       (R,   R,   RI),   # 0016: no secrets; admin: upsert
    "v1_enrollment_codes":      (R,   (),  I),    # #101; admin issue (COLUMN_SELECT, no code_hmac)
    "v1_enrollment_attempts":   (RI,  (),  D),    # #101; admin prunes old slots in issue_code
    "v1_admin_audit":           ((),  (),  I),    # W3 0009: append-only, INSERT only
    "v1_display_requests":      (R,   RI,  RI),   # S12 0011: app progress via COLUMN_UPDATE
    "v1_display_reports":       (RI,  R,   R),
    "v1_recording_requests":    (R,   RI,  ()),   # 0013: app progress via COLUMN_UPDATE
    "v1_recording_reports":     (RI,  (),  ()),
    "v1_logger_definitions":    (R,   (),  I),    # 0012: device API reads; admin COLUMN_SELECT, no content
    "v1_command_resolutions":   ((),  R,   R),    # M3 0010: CLI(owner) writes; status read
}
# Column-level SELECT per role kind, for tables that hold a secret-derived column the
# role must never read. Only for tables whose table-level policy has no SELECT.
COLUMN_SELECT: dict[str, dict[str, tuple[str, ...]]] = {
    "app": {},
    "mcp": {
        "v1_devices": ("device_id", "vehicle_id", "revoked_at",
                       "plan_delivery_mode"),                       # not token_sha256
    },
    "admin": {
        "v1_devices": ("device_id", "vehicle_id", "revoked_at", "created_at",
                       "plan_delivery_mode", "display_name", "registered_by"),                       # not token_sha256
        "v1_enrollment_codes": ("enrollment_id", "vehicle_id", "created_at", "expires_at",
                                "consumed_at", "device_id", "revoked_at"),  # not code_hmac
        "v1_logger_definitions": ("definition_id", "vehicle_id", "sha256", "size_bytes",
                                  "file_label", "definition_version", "registered_at",
                                  "ended_at"),                       # not content
        "v1_enrollment_attempts": ("slot",),                       # WHERE of the prune DELETE
    },
}
# Column-level UPDATE per role kind: exactly the columns the runtime code updates
# (product_v1/store.py, commands.py), plus LOCK_COLUMN where only a row lock is needed.
COLUMN_UPDATE: dict[str, dict[str, tuple[str, ...]]] = {
    "app": {
        "v1_vehicles": LOCK_COLUMN,
        "v1_segments": ("profile_revision_id",),
        "v1_ingest_clock": ("last_seq",),
        "v1_latest_values": ("record_id", "captured_at", "ingest_seq"),
        "v1_value_buckets": ("n", "total", "lo", "hi", "first_at", "last_at"),
        "v1_segment_summary": ("n", "first_at", "last_at", "first_received", "last_received"),
        "v1_device_status": ("reported_at", "received_at", "state"),
        "v1_command_requests": ("status", "lease_until", "updated_at"),
        "v1_enrollment_codes": ("consumed_at", "device_id"),
        "v1_enrollment_attempts": ("attempts",),
        "v1_display_requests": ("status", "status_reason", "fetched_at", "updated_at"),
        "v1_recording_requests": ("status", "status_reason", "run_id", "fetched_at", "updated_at"),
    },
    "mcp": {
        "v1_vehicles": LOCK_COLUMN,
        "v1_tasks": ("state",),                          # measurement.direct (M3.1)
        "v1_command_requests": ("status", "updated_at"),
        "v1_display_requests": ("status", "status_reason", "updated_at"),   # S12 supersede
        "v1_recording_requests": ("status", "status_reason", "updated_at"),   # 0013 close expired
    },
    "admin": {
        "v1_vehicles": ("display_name", "removed_at"),   # rename, remove/restore; also enables SELECT ... FOR UPDATE
        # credentials.revoke_device; device name; which device may receive remote changes (Web Console)
        "v1_devices": ("revoked_at", "plan_delivery_mode", "display_name"),
        "v1_enrollment_codes": ("revoked_at",),  # supersede/revoke pending codes
        "v1_tasks": ("state",),                  # measurement.approval (W4)
        "v1_approval_scopes": ("revoked_at",),
        "v1_command_requests": ("status", "updated_at"),
        "v1_display_requests": ("status", "status_reason", "updated_at"),   # S12 supersede/cancel
        "v1_logger_definitions": ("ended_at", "content"),   # 0012: end + erase (trigger-enforced)
        "v1_vehicle_access": ("role", "show_position", "allow_ai", "expires_at", "updated_at"),
        "v1_mcp_subjects": ("label", "disabled_at"),
        "v1_server_settings": ("value", "updated_at"),
    },
}
# Tables whose serial sequence the role must be able to use (INSERT with default id).
SEQUENCE_USE = {"app": ("v1_reconciliations",), "mcp": (), "admin": ("v1_mcp_grant_audit",)}

TABLE_PRIVS = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{2,62}$")
PASSWORD = re.compile(r"^[A-Za-z0-9_\-]{24,}$")


SCRAM_ITERATIONS = 4096  # PostgreSQL's default scram_iterations


class RoleError(RuntimeError):
    pass


def scram_verifier(password: str, iterations: int = SCRAM_ITERATIONS, salt: bytes | None = None) -> str:
    """PostgreSQL SCRAM-SHA-256 verifier (RFC 5802/7677), computed client-side.

    The server stores a value in this format as-is, so the plaintext never leaves this
    process. Passwords here are ASCII ([A-Za-z0-9_-]), for which SASLprep is the identity.
    """
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def expected(kind: str) -> dict[str, set[str]]:
    idx = KINDS.index(kind)
    return {t: set(p[idx]) for t, p in POLICY.items()}


def _v1_tables(db) -> set[str]:
    rows = db.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                         WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
                           AND c.relname LIKE 'v1\\_%'""").fetchall()
    return {r[0] for r in rows}


def _classify(db) -> None:
    present = _v1_tables(db)
    unknown, missing = sorted(present - POLICY.keys()), sorted(POLICY.keys() - present)
    if unknown or missing:
        raise RoleError(json.dumps({"error": "policy_mismatch", "unclassified_tables": unknown,
                                    "missing_tables": missing,
                                    "hint": "update product_v1/db_roles.py POLICY with the migration"}))


def _password(env_name: str) -> str:
    value = os.environ.get(env_name, "")
    if not PASSWORD.match(value):
        raise RoleError(f"{env_name} must be set: URL-safe [A-Za-z0-9_-], 24+ characters")
    return value


def _role_name(name: str) -> str:
    if not ROLE_NAME.match(name):
        raise RoleError(f"invalid role name: {name!r}")
    return name


def _role_exists(db, role: str) -> bool:
    return db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone() is not None


def _roles(db, app_role: str, mcp_role: str, admin_role: str | None) -> dict[str, str]:
    """kind -> role name. The admin role is included only when requested and either
    ROMLOGGER_ADMIN_DB_PASSWORD is set or the role already exists."""
    roles = {"app": _role_name(app_role), "mcp": _role_name(mcp_role)}
    if admin_role and (os.environ.get(ADMIN_PASSWORD_ENV) or _role_exists(db, _role_name(admin_role))):
        roles["admin"] = _role_name(admin_role)
    if len(set(roles.values())) != len(roles):
        raise RoleError("app, mcp and admin roles must differ")
    return roles


def apply(db, app_role: str, mcp_role: str, admin_role: str | None = None) -> dict:
    roles = _roles(db, app_role, mcp_role, admin_role)
    owner = db.execute("SELECT current_user").fetchone()[0]
    if owner in roles.values():
        raise RoleError("run apply as the owner/migration role, not as a runtime role")
    _classify(db)
    env = {"app": APP_PASSWORD_ENV, "mcp": MCP_PASSWORD_ENV, "admin": ADMIN_PASSWORD_ENV}
    # None = keep the existing admin password (role exists, env not set).
    passwords = {roles[k]: (_password(env[k]) if k != "admin" or os.environ.get(env[k]) else None)
                 for k in roles}
    dbname = db.execute("SELECT current_database()").fetchone()[0]
    attrs = sql.SQL("LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS")
    for role, pw in passwords.items():
        ident = sql.Identifier(role)
        exists = _role_exists(db, role)
        verb = sql.SQL("ALTER ROLE") if exists else sql.SQL("CREATE ROLE")
        if pw is None:
            db.execute(sql.SQL("ALTER ROLE {} {}").format(ident, attrs))
        else:
            db.execute(sql.SQL("{} {} {} PASSWORD {}").format(verb, ident, attrs,
                                                                sql.Literal(scram_verifier(pw))))
        # A runtime role must not inherit anyone else's privileges.
        for (granted,) in db.execute("""SELECT r.rolname FROM pg_auth_members m
                                        JOIN pg_roles r ON r.oid=m.roleid
                                        JOIN pg_roles u ON u.oid=m.member WHERE u.rolname=%s""",
                                     (role,)).fetchall():
            db.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(granted), ident))
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), ident))
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(ident))
        db.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(ident))
        db.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(ident))
        db.execute(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(ident))
    for kind, role in roles.items():
        ident = sql.Identifier(role)
        for table, privs in expected(kind).items():
            if privs:
                db.execute(sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                    sql.SQL(", ").join(sql.SQL(p) for p in sorted(privs)), sql.Identifier(table), ident))
        for table, cols in COLUMN_SELECT[kind].items():
            db.execute(sql.SQL("GRANT SELECT ({}) ON TABLE {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in cols), sql.Identifier(table), ident))
        for table, cols in COLUMN_UPDATE[kind].items():
            db.execute(sql.SQL("GRANT UPDATE ({}) ON TABLE {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in cols), sql.Identifier(table), ident))
        for table in SEQUENCE_USE[kind]:
            for seq in _serial_sequences(db, table):
                db.execute(sql.SQL("GRANT USAGE ON SEQUENCE {} TO {}").format(sql.SQL(seq), ident))
    return {"status": "applied", "owner": owner, "database": dbname,
            "roles": roles, "tables": len(POLICY)}


def inspect(db, role: str) -> dict:
    """Live privileges of ``role`` on every public table (ignores PUBLIC-only grants)."""
    rows = db.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                         WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')""").fetchall()
    out = {}
    for (table,) in rows:
        privs = {p for p in TABLE_PRIVS
                 if db.execute("SELECT has_table_privilege(%s, %s, %s)",
                               (role, sql.Identifier(table).as_string(db), p)).fetchone()[0]}
        if privs:
            out[table] = privs
    return out


COLUMN_PRIVS = ("SELECT", "INSERT", "UPDATE", "REFERENCES")


def inspect_columns(db, role: str) -> set[tuple[str, str, str]]:
    """(table, column, privilege) the role effectively holds on every public table column,
    whether granted table-wide or per column."""
    rows = db.execute("""SELECT c.relname, a.attname, p.priv
                         FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                         JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
                         CROSS JOIN unnest(%s::text[]) AS p(priv)
                         WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
                           AND has_column_privilege(%s, c.oid, a.attnum, p.priv)""",
                      (list(COLUMN_PRIVS), role)).fetchall()
    return {(r[0], r[1], r[2]) for r in rows}


def expected_columns(db, kind: str) -> set[tuple[str, str, str]]:
    want = expected(kind)
    rows = db.execute("""SELECT c.relname, a.attname FROM pg_class c
                         JOIN pg_namespace n ON n.oid=c.relnamespace
                         JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
                         WHERE n.nspname='public' AND c.relname = ANY(%s)""",
                      (list(want),)).fetchall()
    out = set()
    for table, col in rows:
        for priv in COLUMN_PRIVS:
            if (priv in want[table]
                    or (priv == "UPDATE" and col in COLUMN_UPDATE[kind].get(table, ()))
                    or (priv == "SELECT" and col in COLUMN_SELECT[kind].get(table, ()))):
                out.add((table, col, priv))
    return out


def _serial_sequences(db, table: str) -> list[str]:
    rows = db.execute("""SELECT pg_get_serial_sequence(quote_ident(%s), a.attname)
                         FROM pg_attribute a WHERE a.attrelid=%s::regclass AND a.attnum>0
                           AND pg_get_serial_sequence(quote_ident(%s), a.attname) IS NOT NULL""",
                      (table, table, table)).fetchall()
    return [r[0] for r in rows]


def check(db, app_role: str, mcp_role: str, admin_role: str | None = None) -> dict:
    problems: list[str] = []
    try:
        _classify(db)
    except RoleError as exc:
        problems.append(str(exc))
    roles = {"app": app_role, "mcp": mcp_role}
    if admin_role and _role_exists(db, admin_role):   # optional: checked only if present
        roles["admin"] = admin_role
    for kind, role in roles.items():
        r = db.execute("""SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin
                          FROM pg_roles WHERE rolname=%s""", (role,)).fetchone()
        if r is None:
            problems.append(f"{kind}: role {role} does not exist")
            continue
        if any(r[:5]) or not r[5]:
            problems.append(f"{kind}: role {role} has elevated attributes or cannot log in")
        if db.execute("SELECT has_schema_privilege(%s,'public','CREATE')", (role,)).fetchone()[0]:
            problems.append(f"{kind}: role {role} can CREATE in schema public")
        if db.execute("""SELECT count(*) FROM pg_auth_members m JOIN pg_roles u ON u.oid=m.member
                         WHERE u.rolname=%s""", (role,)).fetchone()[0]:
            problems.append(f"{kind}: role {role} is a member of another role")
        live, want = inspect(db, role), expected(kind)
        for table in sorted(set(live) | {t for t, p in want.items() if p}):
            have, need = live.get(table, set()), want.get(table, set())
            if have != need:
                problems.append(f"{kind}: {table} has {sorted(have)}, policy {sorted(need)}")
        # Column level, every public table: catches column grants on tables the policy
        # gives no table-level privilege for (e.g. SELECT(token_sha256) on v1_devices).
        have_cols = inspect_columns(db, role)
        want_cols = expected_columns(db, kind)
        for item in sorted(have_cols - want_cols):
            problems.append(f"{kind}: extra column privilege {item[2]}({item[1]}) on {item[0]}")
        for item in sorted(want_cols - have_cols):
            problems.append(f"{kind}: missing column privilege {item[2]}({item[1]}) on {item[0]}")
        # Sequences: only USAGE on the serial sequences of SEQUENCE_USE[kind].
        want_seq = {db.execute("SELECT %s::regclass::text", (seq,)).fetchone()[0]
                    for t in SEQUENCE_USE[kind] for seq in _serial_sequences(db, t)}
        for seq, priv in db.execute("""SELECT c.oid::regclass::text, p.priv
                                       FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                                       CROSS JOIN unnest(ARRAY['USAGE','SELECT','UPDATE']) AS p(priv)
                                       WHERE n.nspname='public' AND c.relkind='S'
                                         AND has_sequence_privilege(%s, c.oid, p.priv)""",
                                    (role,)).fetchall():
            if not (priv == "USAGE" and seq in want_seq):
                problems.append(f"{kind}: extra sequence privilege {priv} on {seq}")
        for seq in sorted(want_seq):
            if not db.execute("SELECT has_sequence_privilege(%s, %s, 'USAGE')", (role, seq)).fetchone()[0]:
                problems.append(f"{kind}: missing USAGE on {seq}")
    return {"status": "ok" if not problems else "mismatch", "problems": problems,
            "admin_role": "checked" if "admin" in roles else "absent"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Product runtime DB roles (least privilege)")
    parser.add_argument("action", choices=("apply", "check"))
    parser.add_argument("--app-role", default=DEFAULT_APP_ROLE)
    parser.add_argument("--mcp-role", default=DEFAULT_MCP_ROLE)
    parser.add_argument("--admin-role", default=DEFAULT_ADMIN_ROLE,
                        help="optional management API role (managed only if "
                             f"{ADMIN_PASSWORD_ENV} is set or the role exists)")
    args = parser.parse_args(argv)
    url = os.environ.get("DATABASE_URL")
    if not url:
        print(json.dumps({"error": "DATABASE_URL (owner/migration role) is required"}), file=sys.stderr)
        return 2
    try:
        with psycopg.connect(url) as db:
            result = (apply if args.action == "apply" else check)(db, args.app_role, args.mcp_role,
                                                                  args.admin_role)
    except RoleError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in ("applied", "ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
