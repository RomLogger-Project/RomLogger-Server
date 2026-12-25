"""Index that answers "which observations of this run, when" without reading the records.

Revision ID: 0022_run_time_index
Revises: 0021_segment_summary

``v1_records`` rows carry the whole received record, so finding the observations of one run read
hundreds of MB. After the server had been idle that came from disk and a graph hit the 5 s limit.
The INCLUDE columns are what the graph query needs, so it reads only this index.

An index-only scan still visits rows on pages not yet vacuumed. The default starts a vacuum after
20 % new rows, which leaves the newest runs out; 2 % keeps them covered.

Purely additive: one index and two storage parameters. No data changes.
"""
from alembic import op

revision = "0022_run_time_index"
down_revision = "0021_segment_summary"
branch_labels = None
depends_on = None

TABLES = ("v1_records", "v1_values")


def upgrade():
    op.execute("""CREATE INDEX v1_records_run_time ON v1_records(run_id, captured_at)
        INCLUDE (record_id, segment_id, profile_revision_id, vehicle_id, source_kind, received_at)
        WHERE kind='observation'""")
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} SET (autovacuum_vacuum_insert_scale_factor = 0.02)")


def downgrade():
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} RESET (autovacuum_vacuum_insert_scale_factor)")
    op.execute("DROP INDEX v1_records_run_time")
