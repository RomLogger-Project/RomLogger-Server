"""Ten-second summaries of the stored values.

Revision ID: 0020_value_buckets
Revises: 0018_vehicle_device_admin

``v1_value_buckets`` holds count/sum/min/max of each parameter per segment and ten seconds of
capture time. Ingest maintains it in the same transaction as the records, so a whole drive is
summarized without reading its records (hundreds of thousands per hour).

Purely additive: one table, filled once from the existing records.
"""
from alembic import op

revision = "0020_value_buckets"
down_revision = "0018_vehicle_device_admin"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_value_buckets (
          segment_id uuid NOT NULL REFERENCES v1_segments(segment_id),
          parameter_id text NOT NULL,
          synthetic boolean NOT NULL,
          bucket_start timestamptz NOT NULL,
          vehicle_id uuid NOT NULL,
          run_id uuid NOT NULL,
          profile_revision_id uuid NOT NULL,
          n integer NOT NULL,
          total double precision NOT NULL,
          lo double precision NOT NULL,
          hi double precision NOT NULL,
          first_at timestamptz NOT NULL,
          last_at timestamptz NOT NULL,
          PRIMARY KEY (segment_id, parameter_id, synthetic, bucket_start)
        )
    """)
    op.execute("""
        INSERT INTO v1_value_buckets(segment_id,parameter_id,synthetic,bucket_start,vehicle_id,run_id,
          profile_revision_id,n,total,lo,hi,first_at,last_at)
        SELECT r.segment_id, v.parameter_id, r.source_kind='synthetic',
          date_bin('10 seconds', r.captured_at, 'epoch'), r.vehicle_id, r.run_id, r.profile_revision_id,
          count(*), sum(v.value), min(v.value), max(v.value), min(r.captured_at), max(r.captured_at)
        FROM v1_records r JOIN v1_values v ON v.record_id=r.record_id
        WHERE r.kind='observation'
        GROUP BY 1,2,3,4,5,6,7
    """)
    op.execute("CREATE INDEX v1_value_buckets_vehicle_time ON v1_value_buckets(vehicle_id, bucket_start)")


def downgrade():
    op.execute("DROP TABLE v1_value_buckets")
