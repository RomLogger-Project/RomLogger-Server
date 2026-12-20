"""#72 fail-closed acceptance: broken, unknown or partial schemas never serve or ACK.

Each case builds a deliberately bad disposable DB and checks that
(1) ``migrate upgrade`` refuses or leaves the DB as it was,
(2) ``migrate check`` exits non-zero, and
(3) the product API refuses to start (startup schema check) or, where the
    version is right but an object is missing, never returns a success ACK.
"""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

import disposable_pg as dpg
from acc_helpers import provision, scalar
from synthetic_client import SyntheticAgent

SCHEMA_SQL = Path(dpg.REPO, "product_v1", "schema.sql")


def assert_api_refuses_start(api, url):
    with pytest.raises(RuntimeError):
        with api(url):
            pass


def test_empty_database_is_not_served(disposable, api, use_db):
    url = disposable("empty")
    from product_v1 import store

    use_db(url)
    with pytest.raises(RuntimeError, match="not migrated"):
        store.require_schema()
    assert dpg.migrate_check(url).returncode != 0
    assert_api_refuses_start(api, url)


def test_older_revision_is_not_served(disposable, api):
    previous = dpg.chain()[-2]
    url = disposable("older")
    assert dpg.migrate(url, previous).returncode == 0
    assert dpg.migrate_check(url).returncode != 0
    assert_api_refuses_start(api, url)


def test_unknown_future_revision_fails_closed(head_db, api):
    with psycopg.connect(head_db) as db:
        db.execute("UPDATE v1_alembic_version SET version_num='9999_unknown_future'")
    before = dpg.schema_fingerprint(head_db)
    upgrade = dpg.migrate(head_db)
    assert upgrade.returncode != 0
    assert dpg.schema_fingerprint(head_db) == before
    assert dpg.migrate_check(head_db).returncode != 0
    assert_api_refuses_start(api, head_db)


def test_unmanaged_v1_tables_block_initial_migration(disposable):
    url = disposable("unmanaged")
    with psycopg.connect(url) as db:
        db.execute(SCHEMA_SQL.read_text())
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES "
                   "('00000000-0000-4000-8000-000000000001','Synthetic vehicle unmanaged')")
    before = dpg.data_digest(url)
    upgrade = dpg.migrate(url)
    assert upgrade.returncode != 0
    assert dpg.current_version(url) is None, "must not auto-stamp an unmanaged schema"
    assert dpg.data_digest(url) == before


def test_tampered_constraint_blocks_0004_and_rolls_back(disposable):
    url = disposable("tampered")
    assert dpg.migrate(url, "0003_commands").returncode == 0
    with psycopg.connect(url) as db:
        db.execute("ALTER TABLE v1_records DROP CONSTRAINT v1_records_source_kind_check")
        db.execute("""ALTER TABLE v1_records ADD CONSTRAINT v1_records_source_kind_check
                      CHECK (source_kind IS NOT NULL)""")
    upgrade = dpg.migrate(url)
    assert upgrade.returncode != 0
    assert "refusing to migrate" in upgrade.stderr
    assert dpg.current_version(url) == "0003_commands"
    assert "sensor_kind" not in dpg.columns(url, "v1_records"), "partial DDL must roll back"


def test_missing_object_at_head_never_acks(head_db, api):
    """Version is correct but a table is gone: no 2xx ACK, nothing committed."""
    ident = provision(head_db, "broken")
    with psycopg.connect(head_db) as db:
        db.execute("DROP TABLE v1_values")
    with api(head_db, raise_server_exceptions=False) as client:
        agent = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"])
        assert agent.register_profile("ecu").status_code == 201
        resp = agent.send(agent.ecu_records(3))
        assert resp.status_code >= 500
        assert "v1_values" not in resp.text, "internal object names must not leak"
    assert scalar(head_db, "SELECT count(*) FROM v1_records") == 0


def test_unreachable_database_is_not_served(api):
    url = "postgresql://nobody:nothing@127.0.0.1:1/rl_acc_unreachable"
    with pytest.raises((RuntimeError, psycopg.OperationalError)):
        with api(url):
            pass
