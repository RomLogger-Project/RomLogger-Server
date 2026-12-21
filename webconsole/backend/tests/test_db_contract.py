"""The web role really is read-only and cannot see secrets; violations fail closed."""
import psycopg
import pytest
from fastapi.testclient import TestClient

from romlogger_web.app import create_app
from romlogger_web.config import Settings
from romlogger_web.db import Database


def web(pg):
    return psycopg.connect(pg["web_url"], autocommit=True)


def test_status_ok(client):
    r = client.get("/api/status")
    assert r.status_code == 200, r.text
    assert r.json()["contract"] == {"ok": True, "code": "ok", "schema_version": "0009_admin_audit",
                                    "problems": []}
    assert r.json()["limits"]["analysis"]["max_targets"] == 4


@pytest.mark.parametrize("stmt", [
    "INSERT INTO v1_vehicles(vehicle_id, display_name) VALUES (gen_random_uuid(), 'x')",
    "UPDATE v1_records SET captured_at = now()",
    "DELETE FROM v1_values",
    "TRUNCATE v1_values",
    "CREATE TABLE web_probe(x int)",
    "SELECT token_sha256 FROM v1_devices",
    "SELECT * FROM v1_devices",
    "SELECT * FROM v1_enrollment_codes",
    "SELECT * FROM v1_mcp_subjects",
    "SELECT * FROM v1_measurement_plans",
    "SELECT content_hash FROM v1_records",
    "SELECT plan_delivery_mode FROM v1_devices",
])
def test_web_role_cannot(pg, stmt):
    with web(pg) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute(stmt)


def test_web_role_defaults_read_only(pg):
    with web(pg) as conn:
        assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
        assert conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0] is False
        assert conn.execute("SELECT count(*) FROM v1_records").fetchone()[0] > 0


@pytest.mark.parametrize("grant,revoke", [
    ("GRANT INSERT ON v1_values TO romlogger_web", "REVOKE INSERT ON v1_values FROM romlogger_web"),
    ("GRANT SELECT (token_sha256) ON v1_devices TO romlogger_web",
     "REVOKE SELECT (token_sha256) ON v1_devices FROM romlogger_web"),
    ("GRANT SELECT ON v1_enrollment_codes TO romlogger_web",
     "REVOKE SELECT ON v1_enrollment_codes FROM romlogger_web"),
    ("GRANT pg_read_all_data TO romlogger_web", "REVOKE pg_read_all_data FROM romlogger_web"),
    ("REVOKE SELECT (captured_at) ON v1_records FROM romlogger_web",
     "GRANT SELECT (captured_at) ON v1_records TO romlogger_web"),
])
def test_contract_violation_fails_closed(pg, owner, grant, revoke):
    s = Settings(database_url=pg["web_url"])
    db = Database(s)
    owner.execute(grant)
    try:
        with TestClient(create_app(s, db)) as c:
            r = c.get("/api/vehicles")
            assert r.status_code == 503
            assert r.json()["error"]["code"] in ("contract_violation", "schema_mismatch")
            st = c.get("/api/status")
            assert st.status_code == 503 and st.json()["contract"]["problems"]
    finally:
        owner.execute(revoke)
        db.close()


def test_unverified_schema_version_fails_closed(pg):
    s = Settings(database_url=pg["web_url"], schema_versions=("9999_other",))
    db = Database(s)
    with TestClient(create_app(s, db)) as c:
        r = c.get("/api/vehicles")
        assert r.status_code == 503
        assert any("9999" not in p and "0009_admin_audit" in p for p in c.get("/api/status").json()["contract"]["problems"])
    db.close()


def test_owner_role_is_rejected(pg):
    """Running with an owner/superuser URL must not serve data."""
    s = Settings(database_url=pg["owner_url"])
    db = Database(s)
    with TestClient(create_app(s, db)) as c:
        assert c.get("/api/vehicles").status_code == 503
    db.close()


def test_errors_do_not_leak_db_details(pg):
    s = Settings(database_url=pg["web_url"].replace("romlogger_web", "no_such_role"))
    db = Database(s)
    with TestClient(create_app(s, db)) as c:
        r = c.get("/api/vehicles")
        assert r.status_code == 503
        assert "no_such_role" not in r.text and pg["name"] not in r.text
    db.close()
