"""Index for the newest observation of a profile revision.

Revision ID: 0014_latest_value_index
Revises: 0013_recording_requests

One index on ``v1_records``; no table, column or row changes. Used by the read model to
find the current value of a parameter without reading all records of the vehicle.
"""
from alembic import op

revision = "0014_latest_value_index"
down_revision = "0013_recording_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE INDEX v1_records_profile_time
        ON v1_records(vehicle_id, profile_revision_id, captured_at, ingest_seq)
        WHERE kind='observation'
    """)


def downgrade():
    op.execute("DROP INDEX v1_records_profile_time")
