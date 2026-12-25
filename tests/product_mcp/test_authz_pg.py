"""0007_mcp_authz on real PostgreSQL 16: migration, admin CLI + audit, and MCP authorization that
follows grant changes immediately (revocation without waiting for token expiry)."""
import os
import subprocess
import sys
from types import SimpleNamespace

import httpx
import psycopg
import pytest

from conftest import ROOT, authorize, base_env, call, free_port, idp_scopes, running, tool_result

DB = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="DATABASE_URL (PostgreSQL 16) not set")
V1 = "00000000-0000-4000-8000-0000000000a1"
V2 = "00000000-0000-4000-8000-0000000000a2"


@pytest.fixture(scope="module")
def db():
    subprocess.run([sys.executable, "-m", "product_v1.migrate", "upgrade"], cwd=ROOT, check=True,
                   env={**os.environ, "PYTHONPATH": str(ROOT)})
    with psycopg.connect(DB, autocommit=True) as conn:
        for vid, n in ((V1, 1), (V2, 2)):
            conn.execute("INSERT INTO v1_vehicles (vehicle_id, display_name) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                         (vid, f"Synthetic vehicle {n}"))
        conn.execute("DELETE FROM v1_mcp_subjects WHERE subject LIKE 'http://localhost:%'")
        yield conn


def admin(*argv):
    from product_mcp import admin as admin_mod

    parser_args = SimpleNamespace(cmd=argv[0], subject=None, role=None, vehicle=None, label=None, actor="pytest")
    it = iter(argv[1:])
    for k in it:
        setattr(parser_args, k.lstrip("-"), next(it))
    return admin_mod.run(parser_args, DB)


def test_migration_head_and_constraints(db):
    assert db.execute("SELECT version_num FROM v1_alembic_version").fetchone()[0] == "0018_vehicle_device_admin"
    db.execute("INSERT INTO v1_mcp_subjects (subject) VALUES ('x|constraint-test') ON CONFLICT DO NOTHING")
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("INSERT INTO v1_mcp_role_grants (subject, role) VALUES ('x|constraint-test','superuser')")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db.execute("INSERT INTO v1_mcp_vehicle_grants (subject, vehicle_id) VALUES "
                   "('x|constraint-test','00000000-0000-4000-8000-00000000ffff')")
    db.execute("DELETE FROM v1_mcp_subjects WHERE subject='x|constraint-test'")


def test_admin_cli_and_audit(db):
    s = "http://localhost:1|cli-user"
    start = db.execute("SELECT coalesce(max(audit_id), 0) FROM v1_mcp_grant_audit").fetchone()[0]
    with pytest.raises(SystemExit):
        admin("grant-role", "--subject", s, "--role", "reader")  # unknown subject
    admin("add-subject", "--subject", s, "--label", "synthetic test user")
    with pytest.raises(SystemExit):
        admin("grant-role", "--subject", s, "--role", "owner")
    with pytest.raises(SystemExit):
        admin("grant-vehicle", "--subject", s, "--vehicle", "00000000-0000-4000-8000-00000000ffff")
    admin("grant-role", "--subject", s, "--role", "reader")
    out = admin("grant-vehicle", "--subject", s, "--vehicle", V1)
    assert out["roles"] == ["reader"] and out["vehicle_ids"] == [V1] and not out["disabled"]
    admin("grant-role", "--subject", s, "--role", "reader")       # no-op: not audited
    admin("revoke-role", "--subject", s, "--role", "planner")     # no-op: not audited
    out = admin("disable", "--subject", s)
    assert out["disabled"] is True
    admin("disable", "--subject", s)                              # no-op: not audited
    actions = [r[0] for r in db.execute(
        "SELECT action FROM v1_mcp_grant_audit WHERE subject=%s AND audit_id > %s ORDER BY audit_id", (s, start))]
    assert actions == ["add_subject", "grant_role", "grant_vehicle", "disable_subject"]
    from product_mcp.authz import PgGrantStore, principal_for
    p = principal_for(PgGrantStore(DB), s)
    assert p.roles == frozenset() and p.vehicle_ids == frozenset()  # disabled -> nothing


def test_cli_entrypoint_runs(db):
    r = subprocess.run([sys.executable, "-m", "product_mcp.admin", "show", "--subject", "http://localhost:1|nobody"],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0 and '"exists": false' in r.stdout


def test_mcp_follows_grant_changes_immediately(db, idp, tmp_path):
    subject = f"{idp}|pg-alice"
    admin("add-subject", "--subject", subject)
    admin("grant-role", "--subject", subject, "--role", "reader")
    admin("grant-vehicle", "--subject", subject, "--vehicle", V1)
    port = free_port()
    env = base_env(idp, port, tmp_path / "store", MCP_GRANTS="db", DATABASE_URL=DB)
    with running(env, port) as srv:
        assert httpx.get(srv["base"] + "/healthz").json()["status"] == "ok"
        with idp_scopes("telemetry.read"):
            at = authorize(srv, "pg-alice")["token"]["access_token"]
        assert [v["vehicle_id"] for v in tool_result(call(srv, at, "list_vehicles"))["vehicles"]] == [V1]
        assert tool_result(call(srv, at, "list_parameters", {"vehicle_id": V2}))["tool_error"]["code"] == "not_found"
        admin("grant-vehicle", "--subject", subject, "--vehicle", V2)
        assert len(tool_result(call(srv, at, "list_vehicles"))["vehicles"]) == 2
        admin("revoke-vehicle", "--subject", subject, "--vehicle", V1)  # same token, next call
        assert tool_result(call(srv, at, "list_parameters", {"vehicle_id": V1}))["tool_error"]["code"] == "not_found"
        admin("disable", "--subject", subject)
        assert tool_result(call(srv, at, "list_vehicles"))["tool_error"]["code"] == "forbidden"
        admin("enable", "--subject", subject)
        assert tool_result(call(srv, at, "list_vehicles"))["vehicles"]
        admin("revoke-role", "--subject", subject, "--role", "reader")
        assert tool_result(call(srv, at, "list_vehicles"))["tool_error"]["code"] == "forbidden"


def test_db_outage_fails_closed(idp, tmp_path):
    port = free_port()
    env = base_env(idp, port, tmp_path / "store", MCP_GRANTS="db",
                   DATABASE_URL="postgresql://nobody:x@127.0.0.1:1/none")
    with running(env, port) as srv:
        assert httpx.get(srv["base"] + "/healthz").status_code == 503
        with idp_scopes("telemetry.read"):
            at = authorize(srv, "pg-alice")["token"]["access_token"]
        assert tool_result(call(srv, at, "list_vehicles"))["tool_error"]["code"] == "unavailable"
