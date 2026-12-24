"""Where the newest value of each parameter is stored.

Revision ID: 0014_latest_values
Revises: 0013_recording_requests

``v1_latest_values`` holds one row per vehicle, parameter and origin (synthetic or not) that
points to the newest observation with a value. Ingest maintains it in the same transaction as
the records, so the current value of a parameter is found without reading the records.

Purely additive: one table, filled once from the existing records.
"""
from alembic import op

revision = "0014_latest_values"
down_revision = "0013_recording_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_latest_values (
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          parameter_id text NOT NULL,
          synthetic boolean NOT NULL,
          record_id uuid NOT NULL REFERENCES v1_records(record_id),
          captured_at timestamptz NOT NULL,
          ingest_seq bigint NOT NULL,
          PRIMARY KEY (vehicle_id, parameter_id, synthetic)
        )
    """)
    op.execute("""
        INSERT INTO v1_latest_values(vehicle_id,parameter_id,synthetic,record_id,captured_at,ingest_seq)
        SELECT DISTINCT ON (r.vehicle_id, v.parameter_id, r.source_kind='synthetic')
          r.vehicle_id, v.parameter_id, r.source_kind='synthetic', r.record_id, r.captured_at, r.ingest_seq
        FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id
        WHERE r.kind='observation'
        ORDER BY r.vehicle_id, v.parameter_id, r.source_kind='synthetic',
          r.captured_at DESC, r.ingest_seq DESC
    """)


def downgrade():
    op.execute("DROP TABLE v1_latest_values")
