"""Regenerate the synthetic "existing product DB" seeds used by migration acceptance.

The seeds in ``tests/acceptance/fixtures/seed_<revision>.sql`` stand for a
product database that was populated by the real API while the schema was at
that revision (0003 = before #68 sensor_kind, 0004 = main after #78). They are
data-only ``pg_dump --column-inserts`` files of v1_ tables, so they can be
loaded into a disposable DB migrated to exactly that revision and then
upgraded to the current head.

Generation must run on a checkout whose migration head is 0004 (the seed
format is frozen per revision because migrations are immutable). Everything is
synthetic: fixed fictitious UUIDs, a published non-secret device token, fake
coordinates near 0°N 0°E, fixed timestamps.

    ACCEPTANCE_PG_ADMIN_URL=postgresql://user:pw@127.0.0.1:5432/postgres \
        python scripts/acceptance/make_seed.py
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO), str(HERE)]

import disposable_pg as dpg  # noqa: E402
from synthetic_client import SyntheticAgent, sid  # noqa: E402

FIXTURES = REPO / "tests" / "acceptance" / "fixtures"
FIXED_TS = "2026-12-20 00:00:00+00"
EXPECTED_HEAD = "0004_sensor_observations"
# Published synthetic credentials: they only exist in disposable test DBs.
SEEDS = {
    "0003_commands": {"seed": "acceptance-seed-0003", "kinds": (), "legacy_ecu": True,
                      "token": "acceptance_seed_0003_token_NOT_A_SECRET_synthetic_only"},
    "0004_sensor_observations": {"seed": "acceptance-seed-0004", "kinds": ("ecu", "gnss", "imu"),
                                 "legacy_ecu": True,
                                 "token": "acceptance_seed_0004_token_NOT_A_SECRET_synthetic_only"},
}


def seed_identity(revision: str) -> dict:
    spec = SEEDS[revision]
    s = spec["seed"]
    return {"vehicle_id": sid(s, "vehicle"), "device_id": sid(s, "device"),
            "token": spec["token"], "seed": s,
            "task_id": sid(s, "task"), "plan_revision_id": sid(s, "plan"),
            "approval_scope_id": sid(s, "approval"), "command_id": sid(s, "command")}


def provision(url: str, ident: dict, label: str) -> None:
    import psycopg

    now = datetime.now(timezone.utc)
    with psycopg.connect(url) as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (ident["vehicle_id"], f"Synthetic vehicle {label}"))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (ident["device_id"], ident["vehicle_id"],
                    hashlib.sha256(ident["token"].encode()).hexdigest()))
        db.execute("INSERT INTO v1_tasks(task_id,vehicle_id,state) VALUES (%s,%s,'active')",
                   (ident["task_id"], ident["vehicle_id"]))
        db.execute("""INSERT INTO v1_plan_revisions(plan_revision_id,task_id,revision_number)
                      VALUES (%s,%s,1)""", (ident["plan_revision_id"], ident["task_id"]))
        db.execute("""INSERT INTO v1_approval_scopes(approval_scope_id,task_id,vehicle_id,
                      approved_by,allowed_actions,starts_at,expires_at)
                      VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (ident["approval_scope_id"], ident["task_id"], ident["vehicle_id"],
                    "synthetic seed", ["suspend_ai_changes"], now - timedelta(minutes=1),
                    now + timedelta(minutes=10)))
        db.execute("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,
                      plan_revision_id,approval_scope_id,action,issued_at,expires_at)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (ident["command_id"], ident["vehicle_id"], ident["device_id"],
                    ident["task_id"], ident["plan_revision_id"], ident["approval_scope_id"],
                    "suspend_ai_changes", now - timedelta(seconds=5), now + timedelta(minutes=2)))


def populate(url: str, revision: str) -> None:
    os.environ["DATABASE_URL"] = url
    from fastapi.testclient import TestClient
    from product_v1.api import app

    spec, ident = SEEDS[revision], seed_identity(revision)
    provision(url, ident, revision[:4])
    with TestClient(app) as client:
        agent = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"],
                               seed=ident["seed"], clock=fixed_clock)
        for kind in spec["kinds"]:
            assert agent.register_profile(kind).status_code == 201
        legacy = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"],
                                seed=ident["seed"] + "-legacy")
        assert legacy.register_profile("ecu", legacy=True).status_code == 201
        assert agent.register_capabilities().status_code == 201
        assert legacy.send(legacy.ecu_records(6)).status_code == 200
        if spec["kinds"]:
            records = agent.ecu_records(4) + agent.gnss_records(2) + agent.imu_records(3)
            assert agent.send(records).status_code == 200
        assert agent.status().status_code == 200
        # Command claim is opt-in and needs a fresh reconciliation first.
        os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"] = "true"
        try:
            assert agent.reconcile().status_code == 200
            claimed = agent.claim(ident["plan_revision_id"])
        finally:
            os.environ.pop("ROMLOGGER_ENABLE_COMMAND_CLAIM", None)
        assert claimed.status_code == 200 and claimed.json()["status"] == "leased", claimed.text
        reported = agent.report(ident["command_id"], "received",
                                report_id=sid(ident["seed"], "report"))
        assert reported.status_code == 200, reported.text


def fixed_clock() -> datetime:
    return datetime(2026, 12, 20, 0, 30, 0, tzinfo=timezone.utc)


def freeze_timestamps(url: str) -> None:
    import psycopg
    from psycopg import sql

    with psycopg.connect(url) as db:
        cols = db.execute("""SELECT table_name, column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name LIKE 'v1\\_%%'
              AND data_type='timestamp with time zone' AND column_default LIKE 'now()%%'
            ORDER BY 1,2""").fetchall()
        for table, column in cols:
            db.execute(sql.SQL("UPDATE {} SET {}=%s").format(sql.Identifier(table),
                                                             sql.Identifier(column)), (FIXED_TS,))
        # Delivery windows were real "now" so the claim could succeed; pin them too.
        db.execute("""UPDATE v1_approval_scopes SET starts_at='2026-12-20 00:00:00+00',
                      expires_at='2026-12-20 00:10:00+00'""")
        db.execute("""UPDATE v1_command_requests SET issued_at='2026-12-20 00:00:00+00',
                      expires_at='2026-12-20 00:02:00+00',
                      lease_until=CASE WHEN lease_until IS NULL THEN NULL
                                       ELSE '2026-12-20 00:01:00+00'::timestamptz END""")


def dump(url: str, revision: str) -> str:
    args = ["pg_dump", "--data-only", "--column-inserts", "--no-owner", "--no-privileges",
            "--table", "public.v1_*", "--exclude-table", "public.v1_alembic_version",
            "--dbname", url]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    # psql meta-commands (\restrict with a random key) are not SQL; drop them so the
    # seed is deterministic and loadable through a normal driver.
    lines = [line for line in out.splitlines() if not line.startswith("\\")]
    header = [f"-- Synthetic acceptance seed for product-v1 schema {revision}.",
              "-- Generated by scripts/acceptance/make_seed.py. Fictitious IDs, published",
              "-- non-secret token, fake coordinates near 0N 0E. NOT vehicle data.", ""]
    return "\n".join(header + lines) + "\n"


def main() -> int:
    if dpg.head() != EXPECTED_HEAD:
        print(f"Seeds are frozen at {EXPECTED_HEAD}; this checkout's head is {dpg.head()}",
              file=sys.stderr)
        return 2
    admin = dpg.admin_url()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for revision in SEEDS:
        name = "rl_acc_seedgen_" + uuid4().hex[:8]
        url = dpg.create(admin, name)
        try:
            result = dpg.migrate(url, "head")
            if result.returncode:
                print(result.stderr, file=sys.stderr)
                return 1
            populate(url, revision)
            freeze_timestamps(url)
            if revision == "0003_commands":
                # Express the same rows in the pre-#68 shape (no sensor_kind column).
                import psycopg
                with psycopg.connect(url) as db:
                    db.execute("ALTER TABLE v1_records DROP COLUMN sensor_kind CASCADE")
            (FIXTURES / f"seed_{revision}.sql").write_text(dump(url, revision))
            print("wrote", FIXTURES / f"seed_{revision}.sql")
        finally:
            dpg.drop(admin, name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
