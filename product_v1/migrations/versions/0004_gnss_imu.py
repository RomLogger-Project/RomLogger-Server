"""Issue #68: accept GNSS/IMU observation source kinds (measured / synthetic).

Revision ID: 0004_gnss_imu
Revises: 0003_commands

Only the two v1_records CHECK constraints that enumerate source_kind are
replaced. No row is rewritten, no column/index is added or dropped, and the
meaning of existing values is unchanged ('ecu' = actual ECU, 'synthetic' =
synthetic ECU self-test, 'agent' = local app event). Events/gaps keep the
original agent/ecu/synthetic restriction. PoC tables are untouched.

Fail closed: if the 0001 constraints are not exactly as created by the
baseline, refuse instead of guessing.
"""
from alembic import op
from sqlalchemy import text

revision = "0004_gnss_imu"
down_revision = "0003_commands"
branch_labels = None
depends_on = None

EXPECTED = {
    "v1_records_source_kind_check":
        "CHECK ((source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text, 'agent'::text])))",
    "v1_records_check":
        "CHECK ((((kind = 'observation'::text) AND (sequence IS NOT NULL) AND (sequence >= 0) "
        "AND (profile_revision_id IS NOT NULL) AND (segment_id IS NOT NULL) "
        "AND (source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text]))) "
        "OR ((kind = ANY (ARRAY['event'::text, 'gap'::text])) AND (sequence IS NULL) "
        "AND (profile_revision_id IS NULL))))",
}


def upgrade():
    conn = op.get_bind()
    rows = conn.execute(text("""
        SELECT conname, pg_get_constraintdef(oid) AS def FROM pg_constraint
        WHERE conrelid = 'v1_records'::regclass AND contype = 'c'
          AND conname = ANY(:names)
    """), {"names": list(EXPECTED)}).mappings().all()
    found = {r["conname"]: r["def"] for r in rows}
    if found != EXPECTED:
        raise RuntimeError(
            "v1_records source_kind constraints differ from the 0001 baseline; "
            "refusing to replace them: " + ", ".join(sorted(found))
        )
    op.execute("ALTER TABLE v1_records DROP CONSTRAINT v1_records_source_kind_check")
    op.execute("ALTER TABLE v1_records DROP CONSTRAINT v1_records_check")
    op.execute("""
        ALTER TABLE v1_records ADD CONSTRAINT v1_records_source_kind_check_v2
        CHECK (source_kind IN ('ecu','synthetic','agent',
                               'gnss','synthetic_gnss','imu','synthetic_imu'))
    """)
    op.execute("""
        ALTER TABLE v1_records ADD CONSTRAINT v1_records_kind_shape_v2 CHECK (
          (kind='observation' AND sequence IS NOT NULL AND sequence>=0
            AND profile_revision_id IS NOT NULL AND segment_id IS NOT NULL
            AND source_kind IN ('ecu','synthetic','gnss','synthetic_gnss',
                                'imu','synthetic_imu'))
          OR (kind IN ('event','gap') AND sequence IS NULL AND profile_revision_id IS NULL
            AND source_kind IN ('agent','ecu','synthetic'))
        )
    """)


def downgrade():
    raise RuntimeError(
        "No automatic downgrade: GNSS/IMU raw observations must not be dropped or "
        "reclassified. Create a separately reviewed data-preserving migration."
    )
