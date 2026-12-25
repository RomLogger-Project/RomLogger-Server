"""#72 migration / re-run / backup-restore acceptance on disposable PostgreSQL 16.

What "existing data" means here: ``fixtures/seed_<rev>.sql`` were produced by
the real product API while the schema was at <rev> (see
scripts/acceptance/make_seed.py). Each is loaded into a DB migrated to exactly
that revision, then upgraded to the current head. Pre-existing rows must be
byte-identical on their original columns, the PoC namespace must be untouched
and an exact replay of the stored payloads must be recognised as duplicates.
"""
from __future__ import annotations

import psycopg
import pytest

import disposable_pg as dpg
from acc_helpers import FIXTURES, load_seed, provision, scalar
from synthetic_client import SyntheticAgent, run_scenario

SEED_REVISIONS = sorted(p.stem[len("seed_"):] for p in FIXTURES.glob("seed_*.sql"))
SEED_TOKENS = {
    "0003_commands": "acceptance_seed_0003_token_NOT_A_SECRET_synthetic_only",
    "0004_sensor_observations": "acceptance_seed_0004_token_NOT_A_SECRET_synthetic_only",
}


def add_poc_sentinel(url: str) -> None:
    """A PoC-shaped table + row; product migrations must never touch it."""
    with psycopg.connect(url) as db:
        db.execute("CREATE TABLE samples (id bigserial PRIMARY KEY, ts text, data jsonb)")
        db.execute("""INSERT INTO samples(ts,data) VALUES ('2026-12-20T00:00:00Z',
                      '{"P8": 800, "note": "synthetic PoC sentinel"}')""")


def snapshot_columns(url: str) -> dict[str, list[str]]:
    return {t: dpg.columns(url, t) for t in dpg.tables(url) if t != dpg.VERSION_TABLE}


def test_chain_is_linear_and_runtime_expects_head():
    from product_v1 import store

    revisions = dpg.chain()
    assert revisions[0] == "0001_initial"
    assert len(revisions) == len(set(revisions))
    # The API refuses to start unless DB == store.SCHEMA_VERSION, so they must agree.
    assert store.SCHEMA_VERSION == revisions[-1]


def test_fresh_upgrade_is_repeatable_and_checked(disposable):
    url = disposable("fresh")
    first = dpg.migrate(url)
    assert first.returncode == 0, first.stderr
    assert dpg.current_version(url) == dpg.head()
    assert dpg.migrate_check(url).returncode == 0
    before = dpg.schema_fingerprint(url)
    again = dpg.migrate(url)
    assert again.returncode == 0, again.stderr
    assert dpg.schema_fingerprint(url) == before, "re-running upgrade must be a no-op"
    assert all(t.startswith("v1_") for t in dpg.tables(url, prefix=None))


@pytest.mark.parametrize("seed_revision", SEED_REVISIONS)
def test_upgrade_existing_product_db_preserves_data(seed_revision, disposable, api):
    chain = dpg.chain()
    if seed_revision not in chain:
        pytest.fail(f"seed {seed_revision} is not on the migration chain {chain}")
    url = disposable("seed" + seed_revision[:4])
    assert dpg.migrate(url, seed_revision).returncode == 0
    load_seed(url, seed_revision)
    add_poc_sentinel(url)
    poc_before = dpg.data_digest(url, prefix="samples")
    cols_before = snapshot_columns(url)
    data_before = dpg.data_digest(url)
    assert sum(v["rows"] for v in data_before.values()) > 0

    # Step through every later revision one by one (each must commit on its own).
    for revision in chain[chain.index(seed_revision) + 1:]:
        step = dpg.migrate(url, revision)
        assert step.returncode == 0, f"{revision}: {step.stderr}"
        assert dpg.current_version(url) == revision
    assert dpg.migrate_check(url).returncode == 0

    after = dpg.data_digest(url, only_columns=cols_before)
    for table, digest in data_before.items():
        assert after[table] == digest, f"pre-existing rows changed in {table}"
    # 0014, 0020 and 0021 are the only new tables filled from existing rows. 0014: exactly the newest value of each item.
    assert scalar(url, """SELECT count(*) FROM v1_latest_values""") == scalar(url, """
        SELECT count(*) FROM (SELECT DISTINCT r.vehicle_id, v.parameter_id, r.source_kind='synthetic'
          FROM v1_records r JOIN v1_values v USING (record_id)) x""") > 0
    assert scalar(url, """SELECT count(*) FROM v1_latest_values l
        JOIN v1_values lv USING (record_id, parameter_id) WHERE EXISTS (
          SELECT 1 FROM v1_records r JOIN v1_values v USING (record_id)
          WHERE r.vehicle_id=l.vehicle_id AND v.parameter_id=l.parameter_id
            AND (r.source_kind='synthetic')=l.synthetic
            AND (r.captured_at, r.ingest_seq) > (l.captured_at, l.ingest_seq))""") == 0
    # 0020: every stored value is in exactly one ten-second summary.
    assert scalar(url, "SELECT sum(n) FROM v1_value_buckets") == scalar(
        url, "SELECT count(*) FROM v1_values")
    # 0021: every observation is counted in exactly one segment summary.
    assert scalar(url, "SELECT sum(n) FROM v1_segment_summary") == scalar(
        url, "SELECT count(*) FROM v1_records WHERE kind='observation'")
    for table in set(after) - set(data_before) - {"v1_latest_values", "v1_value_buckets", "v1_segment_summary"}:
        assert after[table]["rows"] == 0, f"migration invented rows in new table {table}"
    assert dpg.data_digest(url, prefix="samples") == poc_before, "PoC table was modified"
    if seed_revision == "0003_commands":
        # Rows written before #68 keep sensor_kind NULL (= ECU domain), never rewritten.
        assert scalar(url, "SELECT count(*) FROM v1_records WHERE sensor_kind IS NOT NULL") == 0

    # The upgraded DB serves the old device: exact replays are duplicates, new data commits.
    with psycopg.connect(url) as db:
        device = db.execute("SELECT device_id, vehicle_id FROM v1_devices").fetchone()
        runs = db.execute("""SELECT run_id, array_agg(payload ORDER BY sequence) AS recs
            FROM v1_records WHERE kind='observation' GROUP BY run_id""").fetchall()
        profiles = db.execute("SELECT payload FROM v1_profile_revisions").fetchall()
        max_seq = db.execute("SELECT max(ingest_seq) FROM v1_records").fetchone()[0]
    with api(url) as client:
        agent = SyntheticAgent(client, str(device[0]), str(device[1]), SEED_TOKENS[seed_revision])
        for (payload,) in profiles:
            r = agent.call("PUT", "/profile-revisions/" + payload["profile_revision_id"], payload)
            assert r.status_code == 200 and r.json()["status"] == "already_registered", r.text
        for run_id, recs in runs:
            agent.run_id = str(run_id)
            r = agent.send(list(recs))
            assert r.status_code == 200, r.text
            assert r.json()["duplicate_count"] == len(recs) and r.json()["inserted_count"] == 0
        fresh = SyntheticAgent(client, str(device[0]), str(device[1]), SEED_TOKENS[seed_revision])
        summary = run_scenario(fresh, batches=1, per_batch=3)
        assert summary["ok"], summary
    assert scalar(url, "SELECT min(ingest_seq) FROM v1_records WHERE ingest_seq > %s",
                  (max_seq,)) == max_seq + 1
    final = dpg.migrate(url)
    assert final.returncode == 0 and dpg.current_version(url) == dpg.head()


def test_backup_restore_roundtrip(disposable, head_db, api, tmp_path):
    ident = provision(head_db, "backup")
    with api(head_db) as client:
        agent = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"])
        assert run_scenario(agent, batches=2, per_batch=4)["ok"]
    digest_a, schema_a = dpg.data_digest(head_db), dpg.schema_fingerprint(head_db)
    max_seq = scalar(head_db, "SELECT max(ingest_seq) FROM v1_records")

    dump = tmp_path / "product_v1.dump"
    result = dpg.backup(head_db, dump)
    assert result.returncode == 0, result.stderr
    restored = disposable("restore")
    result = dpg.restore(restored, dump)
    assert result.returncode == 0, result.stderr
    assert dpg.data_digest(restored) == digest_a
    assert dpg.schema_fingerprint(restored) == schema_a
    assert dpg.migrate_check(restored).returncode == 0

    with api(restored) as client:
        again = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"],
                               seed=agent.seed)
        again.profiles = dict(agent.profiles)
        replay = again.send(again.ecu_records(4, rpm0=800.0))
        assert replay.status_code == 200 and replay.json()["duplicate_count"] == 4, replay.text
        again._seq = agent._seq  # continue after the last sequence sent before backup
        new = again.send(again.ecu_records(2, rpm0=5000.0))
        assert new.status_code == 200 and new.json()["inserted_count"] == 2, new.text
    assert scalar(restored, "SELECT max(ingest_seq) FROM v1_records") == max_seq + 2
    assert dpg.data_digest(head_db) == digest_a, "writes to the restored copy leaked to source"

    # Restoring over a non-empty DB fails as a whole and leaves it unchanged.
    before = dpg.data_digest(restored)
    clash = dpg.restore(restored, dump)
    assert clash.returncode != 0
    assert dpg.data_digest(restored) == before


def test_destructive_helpers_refuse_non_disposable_targets(tmp_path):
    for target in ("romlogger", "postgres", "postgresql://u:p@db:5432/romlogger"):
        with pytest.raises(dpg.UnsafeTarget):
            dpg.require_disposable(target)
    with pytest.raises(dpg.UnsafeTarget):
        dpg.restore("postgresql://u:p@127.0.0.1:5432/romlogger", tmp_path / "x.dump")
    with pytest.raises(dpg.UnsafeTarget):
        dpg.migrate("postgresql://u:p@127.0.0.1:5432/romlogger")
    assert dpg.redact("postgresql://u:secret@h:5432/d") == "postgresql://u:***@h:5432/d"
