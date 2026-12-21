"""M3 #144: operator resolution of commands whose execution became UNKNOWN.

Revision ID: 0010_command_resolutions
Revises: 0009_admin_audit

- ``v1_command_resolutions`` is the append-only audit of an operator closing an
  ``unknown`` command - or one stuck in received/applying/applied_unverified
  after its expiry because the device went silent (#147 review P1) - as
  ``failed`` or ``cancelled`` after checking the device's actual state. It never turns unknown into success (``verified`` etc. are not
  allowed by CHECK), and there is at most one resolution per command.
- The free-text reason is the operator's own words about the device check; no
  secret, token or location belongs there (documented in the CLI help).
- Rows can neither be updated nor deleted (trigger reusing ``v1_mp_reject_mutation``
  from 0006).

Purely additive: no existing table, row or migration is modified.
"""
from alembic import op

revision = "0010_command_resolutions"
down_revision = "0009_admin_audit"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_command_resolutions (
          resolution_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          command_id uuid NOT NULL UNIQUE REFERENCES v1_command_requests(command_id),
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          device_id uuid NOT NULL REFERENCES v1_devices(device_id),
          previous_status text NOT NULL CHECK (previous_status IN
            ('unknown','received','applying','applied_unverified')),
          resolved_status text NOT NULL CHECK (resolved_status IN ('failed','cancelled')),
          reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 500),
          device_state_checked boolean NOT NULL CHECK (device_state_checked),
          resolved_by text NOT NULL CHECK (char_length(resolved_by) BETWEEN 1 AND 256),
          resolved_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TRIGGER v1_command_resolutions_immutable
        BEFORE UPDATE OR DELETE ON v1_command_resolutions
        FOR EACH ROW EXECUTE FUNCTION v1_mp_reject_mutation()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: v1_command_resolutions is audit history")
