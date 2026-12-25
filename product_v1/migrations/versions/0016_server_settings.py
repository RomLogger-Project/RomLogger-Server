"""Server settings that the owner changes in the Web Console.

Revision ID: 0016_server_settings
Revises: 0014_latest_values

``v1_server_settings`` holds one row per setting that was changed from its default
(product_v1/server_settings.py). It never holds a secret.

Purely additive: one empty table, so every setting keeps its default.
"""
from alembic import op

revision = "0016_server_settings"
down_revision = "0014_latest_values"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_server_settings (
          key text PRIMARY KEY CHECK (key ~ '^[a-z_]{1,40}$'),
          value jsonb NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)


def downgrade():
    op.execute("DROP TABLE v1_server_settings")
