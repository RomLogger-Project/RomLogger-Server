"""Observation counts and time span of each segment, and an index for gap/event records.

Revision ID: 0021_segment_summary
Revises: 0020_value_buckets

``v1_segment_summary`` holds the number of observations and their first/last times per segment.
Ingest maintains it in the same transaction as the records, so a list of runs no longer reads
every record (hundreds of thousands per hour).

Purely additive: one table, filled once from the existing records, and one partial index.
"""
from alembic import op

revision = "0021_segment_summary"
down_revision = "0020_value_buckets"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_segment_summary (
          segment_id uuid NOT NULL REFERENCES v1_segments(segment_id),
          source_kind text NOT NULL,
          sensor_kind text NOT NULL,
          vehicle_id uuid NOT NULL,
          run_id uuid NOT NULL,
          n bigint NOT NULL,
          first_at timestamptz NOT NULL,
          last_at timestamptz NOT NULL,
          first_received timestamptz NOT NULL,
          last_received timestamptz NOT NULL,
          PRIMARY KEY (segment_id, source_kind, sensor_kind)
        )
    """)
    op.execute("""
        INSERT INTO v1_segment_summary(segment_id,source_kind,sensor_kind,vehicle_id,run_id,
          n,first_at,last_at,first_received,last_received)
        SELECT segment_id, source_kind, COALESCE(sensor_kind,'ecu'), vehicle_id, run_id,
          count(*), min(captured_at), max(captured_at), min(received_at), max(received_at)
        FROM v1_records WHERE kind='observation'
        GROUP BY 1,2,3,4,5
    """)
    op.execute("CREATE INDEX v1_segment_summary_run ON v1_segment_summary(run_id)")
    op.execute("""CREATE INDEX v1_records_marker_time ON v1_records(vehicle_id, captured_at, record_id)
        WHERE kind IN ('gap','event')""")


def downgrade():
    op.execute("DROP INDEX v1_records_marker_time")
    op.execute("DROP TABLE v1_segment_summary")
