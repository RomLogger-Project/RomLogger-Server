"""DB read contract: required columns, forbidden privileges, schema version.

The Web Console must run as a role that can SELECT exactly the columns below
and nothing that writes or exposes secrets. ``check()`` verifies this against
the live database; any problem makes every data endpoint fail closed (503).
Keep in sync with contract/romlogger_web_role.sql and docs/db-read-contract.md.
"""
from __future__ import annotations

import time

from .config import Settings
from .db import Database, DataError

REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "v1_alembic_version": ("version_num",),
    "v1_vehicles": ("vehicle_id", "display_name", "created_at", "removed_at"),
    "v1_vehicle_access": ("user_id", "vehicle_id", "role", "show_position", "allow_ai",
                          "expires_at", "created_at"),
    "v1_devices": ("device_id", "vehicle_id", "revoked_at", "created_at", "display_name",
                   "registered_by"),
    "v1_device_status": ("device_id", "vehicle_id", "reported_at", "received_at", "state"),
    "v1_profile_revisions": ("profile_revision_id", "device_id", "vehicle_id", "payload",
                             "created_at"),
    "v1_runs": ("run_id", "device_id", "vehicle_id", "created_at"),
    "v1_segments": ("segment_id", "run_id", "profile_revision_id", "created_at"),
    "v1_segment_summary": ("segment_id", "source_kind", "sensor_kind", "vehicle_id", "run_id", "n",
                           "first_at", "last_at", "first_received", "last_received"),
    "v1_records": ("record_id", "device_id", "vehicle_id", "run_id", "segment_id", "kind",
                   "sequence", "captured_at", "source_kind", "sensor_kind",
                   "profile_revision_id", "payload", "received_at"),
    "v1_values": ("record_id", "parameter_id", "value"),
    "v1_value_buckets": ("segment_id", "parameter_id", "synthetic", "bucket_start", "run_id",
                         "profile_revision_id", "n", "lo", "hi", "first_at", "last_at"),
    "v1_capability_snapshots": ("snapshot_id", "device_id", "vehicle_id", "logger_version",
                                "observed_at", "created_at"),
    "v1_capability_parameters": ("snapshot_id", "parameter_id", "name", "unit", "availability"),
}

# Columns that must never be readable even though their table is partly allowed.
FORBIDDEN_COLUMNS = {
    "v1_devices": ("token_sha256",),
}

_ROLE = """SELECT current_user AS role, r.rolsuper, r.rolcreatedb, r.rolcreaterole,
    r.rolreplication, r.rolbypassrls,
    has_database_privilege(current_database(), 'CREATE') AS db_create,
    has_schema_privilege('public', 'CREATE') AS schema_create
  FROM pg_roles r WHERE r.rolname = current_user"""

# Every privilege other than SELECT on any public table, and SELECT on any column
# of a table that is not in REQUIRED_COLUMNS, is a contract violation.
_WRITE_PRIVS = """SELECT c.relname, p.priv FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
  CROSS JOIN unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) AS p(priv)
  WHERE c.relkind IN ('r','p','v','m','f') AND has_table_privilege(c.oid, p.priv)
  ORDER BY 1, 2"""

_COLUMN_PRIVS = """SELECT c.relname, a.attname,
    has_column_privilege(c.oid, a.attnum, 'SELECT') AS can_select,
    has_column_privilege(c.oid, a.attnum, 'INSERT')
      OR has_column_privilege(c.oid, a.attnum, 'UPDATE') AS can_write
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
  WHERE c.relkind IN ('r','p','v','m','f')"""

# Membership in any role (e.g. romlogger_app) would allow SET ROLE to a writer even
# when NOINHERIT hides its privileges from has_*_privilege(): forbidden outright.
_MEMBERSHIP = """SELECT g.rolname FROM pg_auth_members m
  JOIN pg_roles g ON g.oid = m.roleid JOIN pg_roles u ON u.oid = m.member
  WHERE u.rolname = current_user ORDER BY 1"""

# Readable relations outside public (other app schemas) are outside the contract.
_OTHER_SCHEMAS = """SELECT n.nspname || '.' || c.relname AS rel FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r','p','v','m','f')
    AND n.nspname NOT IN ('public', 'pg_catalog', 'information_schema')
    AND n.nspname NOT LIKE 'pg\\_%'
    AND has_table_privilege(c.oid, 'SELECT')
  ORDER BY 1 LIMIT 20"""

_SEQ_PRIVS = """SELECT c.relname FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
  WHERE c.relkind = 'S' AND (has_sequence_privilege(c.oid, 'USAGE')
     OR has_sequence_privilege(c.oid, 'UPDATE'))"""


def evaluate(role: dict, write_privs: list, columns: list, seqs: list,
             version: str | None, allowed_versions: tuple[str, ...],
             memberships: list | None = None, other_rels: list | None = None) -> list[str]:
    """Return human-readable contract problems (empty = OK). Pure, for unit tests."""
    problems: list[str] = []
    for flag in ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls",
                 "db_create", "schema_create"):
        if role.get(flag):
            problems.append(f"role has forbidden attribute/privilege: {flag}")
    for row in write_privs:
        problems.append(f"write privilege present: {row['priv']} on {row['relname']}")
    readable = {(c["relname"], c["attname"]) for c in columns if c["can_select"]}
    for c in columns:
        if c["can_write"]:
            problems.append(f"column write privilege present: {c['relname']}.{c['attname']}")
    for table, cols in REQUIRED_COLUMNS.items():
        for col in cols:
            if (table, col) not in readable:
                problems.append(f"required column not readable: {table}.{col}")
    for table, cols in FORBIDDEN_COLUMNS.items():
        for col in cols:
            if (table, col) in readable:
                problems.append(f"secret column readable: {table}.{col}")
    for table, col in sorted(readable):
        if table not in REQUIRED_COLUMNS:
            problems.append(f"column outside the contract is readable: {table}.{col}")
        elif col not in REQUIRED_COLUMNS[table] and col not in FORBIDDEN_COLUMNS.get(table, ()):
            problems.append(f"column outside the contract is readable: {table}.{col}")
    for s in seqs:
        problems.append(f"sequence privilege present: {s['relname']}")
    for m in memberships or []:
        problems.append(f"role is a member of another role: {m['rolname']}")
    for o in other_rels or []:
        problems.append(f"relation outside schema public is readable: {o['rel']}")
    if version is None:
        problems.append("schema version unknown (v1_alembic_version empty or unreadable)")
    elif version not in allowed_versions:
        problems.append(f"schema version {version} is not in the verified list")
    # De-duplicate while keeping order.
    return list(dict.fromkeys(problems))


class ContractChecker:
    """Caches the contract result for a short time so each request stays cheap."""

    TTL_OK = 60.0
    TTL_FAIL = 10.0

    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self._cached: tuple[float, dict] | None = None

    def check(self, force: bool = False) -> dict:
        now = time.monotonic()
        if not force and self._cached and self._cached[0] > now:
            return self._cached[1]
        try:
            with self.db.read() as conn:
                role = conn.execute(_ROLE).fetchone() or {}
                write_privs = conn.execute(_WRITE_PRIVS).fetchall()
                columns = conn.execute(_COLUMN_PRIVS).fetchall()
                seqs = conn.execute(_SEQ_PRIVS).fetchall()
                memberships = conn.execute(_MEMBERSHIP).fetchall()
                other_rels = conn.execute(_OTHER_SCHEMAS).fetchall()
                version = None
                if any(c["relname"] == "v1_alembic_version" and c["attname"] == "version_num"
                       and c["can_select"] for c in columns):
                    row = conn.execute("SELECT version_num FROM v1_alembic_version").fetchone()
                    version = row["version_num"] if row else None
            problems = evaluate(role, write_privs, columns, seqs, version,
                                self.settings.schema_versions, memberships, other_rels)
            result = {"ok": not problems, "code": "ok" if not problems else "contract_violation",
                      "schema_version": version, "problems": problems}
        except DataError as exc:
            result = {"ok": False, "code": exc.code, "schema_version": None,
                      "problems": [exc.message]}
        ttl = self.TTL_OK if result["ok"] else self.TTL_FAIL
        self._cached = (now + ttl, result)
        return result

    def require(self) -> None:
        result = self.check()
        if not result["ok"]:
            if result["code"] == "contract_violation":
                raise DataError(503, "contract_violation",
                                "データベースの構成がこのバージョンに合わないため、データを表示できません")
            raise DataError(503, result["code"], result["problems"][0])
