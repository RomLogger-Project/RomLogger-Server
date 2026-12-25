"""Who may use which vehicle (#192).

Revision ID: 0019_vehicle_access
Revises: 0018_vehicle_device_admin

``v1_vehicle_access`` gives a Web Console user (who is not an owner) one role on one vehicle
(docs/interfaces/vehicle_access_v1.md). ``v1_enrollment_codes.issued_by`` and
``v1_devices.registered_by`` record the Web user who paired a device; NULL for the CLI and for
everything registered before.

Purely additive: one empty table and two nullable columns. Users who are not owners see no
vehicle until a row exists.
"""
from alembic import op

revision = "0019_vehicle_access"
down_revision = "0018_vehicle_device_admin"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_vehicle_access (
          user_id text NOT NULL CHECK (user_id ~ '^[0-9A-Za-z-]{1,64}$'),
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id) ON DELETE CASCADE,
          role text NOT NULL CHECK (role IN ('viewer','manager')),
          show_position boolean NOT NULL DEFAULT false,
          allow_ai boolean NOT NULL DEFAULT false,
          expires_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (user_id, vehicle_id)
        )
    """)
    op.execute("CREATE INDEX v1_vehicle_access_vehicle ON v1_vehicle_access(vehicle_id)")
    op.execute("ALTER TABLE v1_enrollment_codes ADD COLUMN issued_by text")
    op.execute("ALTER TABLE v1_devices ADD COLUMN registered_by text")


def downgrade():
    op.execute("ALTER TABLE v1_devices DROP COLUMN registered_by")
    op.execute("ALTER TABLE v1_enrollment_codes DROP COLUMN issued_by")
    op.execute("DROP TABLE v1_vehicle_access")
