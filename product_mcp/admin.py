"""Management CLI for MCP grants (0007_mcp_authz). Not exposed through MCP.

    python -m product_mcp.admin add-subject  --subject 'ISS|SUB' [--label TEXT]
    python -m product_mcp.admin grant-role   --subject 'ISS|SUB' --role reader
    python -m product_mcp.admin revoke-role  --subject 'ISS|SUB' --role planner
    python -m product_mcp.admin grant-vehicle  --subject 'ISS|SUB' --vehicle UUID
    python -m product_mcp.admin revoke-vehicle --subject 'ISS|SUB' --vehicle UUID
    python -m product_mcp.admin disable --subject 'ISS|SUB'   # immediate deny, history kept
    python -m product_mcp.admin enable  --subject 'ISS|SUB'
    python -m product_mcp.admin show    --subject 'ISS|SUB'

The subject is ``<issuer>|<sub>`` of the verified upstream token; the MCP tool
``get_my_access`` shows it to the signed-in user. Every change is appended to
``v1_mcp_grant_audit`` with ``--actor`` (default: OS user).
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from product_v1.principal import ROLES


def _audit(db, actor, action, subject, detail=None):
    db.execute("INSERT INTO v1_mcp_grant_audit (actor, action, subject, detail) VALUES (%s,%s,%s,%s)",
               (actor, action, subject, Jsonb(detail or {})))


def _require_subject(db, subject):
    if db.execute("SELECT 1 FROM v1_mcp_subjects WHERE subject=%s", (subject,)).fetchone() is None:
        raise SystemExit("unknown subject; run add-subject first")


def _actor(args) -> str | None:
    """Who is recorded in the audit. ``show`` records nothing, so it needs nobody."""
    if args.actor or args.cmd == "show":
        return args.actor
    try:
        return getpass.getuser()
    except (KeyError, OSError):          # a container user without a name
        raise SystemExit("--actor <your name> is required: it is recorded in the audit") from None


def run(args, database_url: str) -> dict:
    actor = _actor(args)
    s = args.subject
    if "|" not in s or len(s) < 3:
        raise SystemExit("subject must be '<issuer>|<sub>'")
    with psycopg.connect(database_url) as db:
        if args.cmd == "add-subject":
            if db.execute("INSERT INTO v1_mcp_subjects (subject, label) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                          (s, args.label)).rowcount:
                _audit(db, actor, "add_subject", s, {"label": args.label})
        elif args.cmd in ("grant-role", "revoke-role"):
            if args.role not in ROLES:
                raise SystemExit(f"role must be one of {sorted(ROLES)}")
            _require_subject(db, s)
            if args.cmd == "grant-role":
                cur = db.execute("INSERT INTO v1_mcp_role_grants (subject, role) VALUES (%s,%s) "
                                 "ON CONFLICT DO NOTHING", (s, args.role))
            else:
                cur = db.execute("DELETE FROM v1_mcp_role_grants WHERE subject=%s AND role=%s", (s, args.role))
            if cur.rowcount:  # audit only real changes
                _audit(db, actor, args.cmd.replace("-", "_"), s, {"role": args.role})
        elif args.cmd in ("grant-vehicle", "revoke-vehicle"):
            vid = UUID(args.vehicle)
            _require_subject(db, s)
            if args.cmd == "grant-vehicle":
                if db.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s", (vid,)).fetchone() is None:
                    raise SystemExit("unknown vehicle")
                cur = db.execute("INSERT INTO v1_mcp_vehicle_grants (subject, vehicle_id) VALUES (%s,%s) "
                                 "ON CONFLICT DO NOTHING", (s, vid))
            else:
                cur = db.execute("DELETE FROM v1_mcp_vehicle_grants WHERE subject=%s AND vehicle_id=%s", (s, vid))
            if cur.rowcount:
                _audit(db, actor, args.cmd.replace("-", "_"), s, {"vehicle_id": str(vid)})
        elif args.cmd in ("disable", "enable"):
            _require_subject(db, s)
            if args.cmd == "disable":
                cur = db.execute("UPDATE v1_mcp_subjects SET disabled_at = now() "
                                 "WHERE subject=%s AND disabled_at IS NULL", (s,))
            else:
                cur = db.execute("UPDATE v1_mcp_subjects SET disabled_at = NULL "
                                 "WHERE subject=%s AND disabled_at IS NOT NULL", (s,))
            if cur.rowcount:
                _audit(db, actor, f"{args.cmd}_subject", s)
        row = db.execute("SELECT label, disabled_at FROM v1_mcp_subjects WHERE subject=%s", (s,)).fetchone()
        roles = sorted(r[0] for r in db.execute("SELECT role FROM v1_mcp_role_grants WHERE subject=%s", (s,)))
        vehicles = sorted(str(r[0]) for r in db.execute(
            "SELECT vehicle_id FROM v1_mcp_vehicle_grants WHERE subject=%s", (s,)))
    return {"subject": s, "exists": row is not None, "label": row[0] if row else None,
            "disabled": bool(row and row[1]), "roles": roles, "vehicle_ids": vehicles}


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="python -m product_mcp.admin", description="Manage product MCP grants")
    p.add_argument("cmd", choices=["add-subject", "grant-role", "revoke-role", "grant-vehicle",
                                   "revoke-vehicle", "disable", "enable", "show"])
    p.add_argument("--subject", required=True)
    p.add_argument("--role")
    p.add_argument("--vehicle")
    p.add_argument("--label")
    p.add_argument("--actor")
    args = p.parse_args(argv)
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is required")
    json.dump(run(args, url), sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
