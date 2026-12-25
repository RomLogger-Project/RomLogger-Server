"""A vehicle can be taken off the lists and put back; a device can have a name.

Revision ID: 0018_vehicle_device_admin
Revises: 0016_server_settings

``removed_at`` hides the vehicle from the Web Console, the management API and MCP. Nothing is
deleted: records, plans and AI grants stay, and clearing the column shows the vehicle again.

``v1_devices.display_name`` is typed by the owner in the Web Console; NULL means no name.

Purely additive: nullable columns, so every existing vehicle stays visible.
"""
from alembic import op

revision = "0018_vehicle_device_admin"
down_revision = "0016_server_settings"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE v1_vehicles ADD COLUMN removed_at timestamptz")
    op.execute("ALTER TABLE v1_devices ADD COLUMN display_name text")


def downgrade():
    op.execute("ALTER TABLE v1_devices DROP COLUMN display_name")
    op.execute("ALTER TABLE v1_vehicles DROP COLUMN removed_at")
