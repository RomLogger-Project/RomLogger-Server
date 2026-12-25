"""Authorization: verified token identity -> Principal via the server-side grant store.

Authentication (who) is done by FastMCP's OAuth proxy before any tool runs.
Authorization (what) is decided here, from server-side data only:

* ``subject`` = ``<issuer>|<sub>`` taken from the *verified* upstream claims.
* roles / vehicles come from ``v1_mcp_*`` tables (``0007_mcp_authz``).
* no subject row, disabled subject, or no grants -> empty Principal -> deny.

Token claims such as ``roles``/``groups`` and anything in a request body are
never used to grant access. Device Bearer tokens never reach this module.
"""
from __future__ import annotations

import hashlib
import json
from typing import Protocol
from uuid import UUID

from product_v1.principal import ROLES, Principal

MCP_ROLES = frozenset({"reader", "planner"})  # approver/admin are CLI-only (contract §2)


class GrantStore(Protocol):
    def lookup(self, subject: str) -> tuple[frozenset[str], frozenset[UUID]] | None: ...

    def ping(self) -> None: ...


def subject_from_claims(claims: dict | None) -> str | None:
    if not claims:
        return None
    iss, sub = claims.get("iss"), claims.get("sub")
    if not isinstance(iss, str) or not isinstance(sub, str) or not iss or not sub:
        return None
    if "|" in iss:
        return None
    return f"{iss}|{sub}"


def subject_ref(subject: str) -> str:
    """Short non-reversible reference for logs (never log the full subject)."""
    return hashlib.sha256(subject.encode()).hexdigest()[:12]


def principal_for(store: GrantStore, subject: str) -> Principal:
    found = store.lookup(subject)
    if not found:
        return Principal(subject=subject, roles=frozenset(), vehicle_ids=frozenset())
    roles, vehicles = found
    # MCP never acts with CLI-only roles even if granted in the table.
    return Principal(subject=subject, roles=frozenset(roles) & MCP_ROLES, vehicle_ids=frozenset(vehicles))


class PgGrantStore:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def _connect(self):
        import psycopg
        return psycopg.connect(self.database_url, connect_timeout=5)

    def ping(self) -> None:
        with self._connect() as db:
            db.execute("SELECT 1 FROM v1_mcp_subjects LIMIT 1")

    def lookup(self, subject: str):
        with self._connect() as db:
            db.execute("SET LOCAL statement_timeout = '3s'")
            row = db.execute(
                "SELECT disabled_at FROM v1_mcp_subjects WHERE subject = %s", (subject,)
            ).fetchone()
            if row is None or row[0] is not None:
                return None
            roles = frozenset(r[0] for r in db.execute(
                "SELECT role FROM v1_mcp_role_grants WHERE subject = %s", (subject,)))
            vehicles = frozenset(r[0] for r in db.execute(
                "SELECT g.vehicle_id FROM v1_mcp_vehicle_grants g "
                "JOIN v1_vehicles v ON v.vehicle_id = g.vehicle_id "
                "WHERE g.subject = %s AND v.removed_at IS NULL", (subject,)))
        return roles, vehicles


class StaticGrantStore:
    """Test-only grant source (MCP_GRANTS=static + MCP_ALLOW_STATIC_GRANTS=1).

    JSON: {"<issuer>|<sub>": {"roles": [...], "vehicle_ids": [...]}}
    """

    def __init__(self, raw: str):
        data = json.loads(raw)
        self._grants = {}
        for subject, g in data.items():
            roles = frozenset(g.get("roles", []))
            if roles - ROLES:
                raise ValueError("unknown role in static grants")
            self._grants[subject] = (roles, frozenset(UUID(v) for v in g.get("vehicle_ids", [])))

    def ping(self) -> None:
        return None

    def lookup(self, subject: str):
        return self._grants.get(subject)
