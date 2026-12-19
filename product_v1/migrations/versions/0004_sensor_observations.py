"""#68: optional GNSS/IMU observations separated from real/synthetic provenance.

Revision ID: 0004_sensor_observations
Revises: 0003_commands

Design (docs/design_decisions.md, ADR-S1-68):
- ``sensor_kind`` (ecu|gnss|imu) says WHICH acquisition domain produced an
  observation. ``source_kind`` keeps saying WHETHER it is real or synthetic.
- Existing values keep their meaning. ``device_sensor`` is a NEW source_kind
  that is only valid for real GNSS/IMU observations; GNSS/IMU can never be
  stored as ``ecu``.
- ``sensor_kind`` is nullable and added WITHOUT a default so that no existing
  row is rewritten. NULL on an observation means "written before 0004", i.e.
  an ECU-domain observation. Events/gaps keep NULL.

No PoC table, raw payload, content hash or existing migration is modified.
The replaced CHECK constraints are verified by exact definition before being
dropped; an unexpected schema fails closed.
"""
from alembic import op
from sqlalchemy import text

revision = "0004_sensor_observations"
down_revision = "0003_commands"
branch_labels = None
depends_on = None

EXPECTED = {
    "v1_records_source_kind_check":
        "CHECK ((source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text, 'agent'::text])))",
    "v1_records_check":
        "CHECK ((((kind = 'observation'::text) AND (sequence IS NOT NULL) AND (sequence >= 0) "
        "AND (profile_revision_id IS NOT NULL) AND (segment_id IS NOT NULL) AND "
        "(source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text]))) OR "
        "((kind = ANY (ARRAY['event'::text, 'gap'::text])) AND (sequence IS NULL) AND "
        "(profile_revision_id IS NULL))))",
}


def upgrade():
    conn = op.get_bind()
    rows = dict(conn.execute(text("""
        SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid = 'v1_records'::regclass AND contype = 'c'
    """)).all())
    for name, definition in EXPECTED.items():
        if rows.get(name) != definition:
            raise RuntimeError(
                f"Unexpected v1_records constraint {name}; refusing to migrate"
            )
    op.execute("ALTER TABLE v1_records ADD COLUMN sensor_kind text")
    op.execute("ALTER TABLE v1_records DROP CONSTRAINT v1_records_source_kind_check")
    op.execute("ALTER TABLE v1_records DROP CONSTRAINT v1_records_check")
    op.execute("""
        ALTER TABLE v1_records ADD CONSTRAINT v1_records_source_kind_check_v2
        CHECK (source_kind IN ('ecu','synthetic','agent','device_sensor'))
    """)
    op.execute("""
        ALTER TABLE v1_records ADD CONSTRAINT v1_records_shape_check_v2 CHECK (
          (kind='observation' AND sequence IS NOT NULL AND sequence>=0
            AND profile_revision_id IS NOT NULL AND segment_id IS NOT NULL
            AND (
              (COALESCE(sensor_kind,'ecu')='ecu' AND source_kind IN ('ecu','synthetic'))
              -- IS NOT NULL is required: NULL IN (...) is UNKNOWN and would pass CHECK.
              OR (sensor_kind IS NOT NULL AND sensor_kind IN ('gnss','imu')
                  AND source_kind IN ('device_sensor','synthetic'))
            ))
          OR (kind IN ('event','gap') AND sequence IS NULL
              AND profile_revision_id IS NULL AND sensor_kind IS NULL
              AND source_kind IN ('ecu','synthetic','agent'))
        )
    """)
    op.execute("""
        CREATE INDEX v1_records_vehicle_sensor_time
        ON v1_records(vehicle_id, sensor_kind, captured_at, record_id)
        WHERE kind='observation'
    """)


def downgrade():
    raise RuntimeError(
        "No automatic downgrade: GNSS/IMU observations must not be dropped or reclassified"
    )
