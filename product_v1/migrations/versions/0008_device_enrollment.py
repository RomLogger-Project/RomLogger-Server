"""#101: one-time pairing codes and DB-backed exchange rate limiting.

Revision ID: 0008_device_enrollment
Revises: 0007_mcp_authz

- ``v1_enrollment_codes`` stores only ``HMAC-SHA256(server secret, code)``; the
  8-digit plaintext code is never persisted. Low entropy is why a keyed HMAC (not
  a bare SHA-256 like the high-entropy device token) is used.
- A code is bound by the operator to an EXISTING vehicle; the exchange can never
  choose or create a vehicle. ``device_id`` is set iff the code was consumed, in
  the same transaction that creates the device.
- ``v1_enrollment_attempts`` counts exchange attempts per (bucket, minute slot)
  so that every worker/process and restarts share one limit.

Purely additive: no existing table, constraint, row or migration is modified.
"""
from alembic import op

revision = "0008_device_enrollment"
down_revision = "0007_mcp_authz"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_enrollment_codes (
          enrollment_id uuid PRIMARY KEY,
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          code_hmac char(64) NOT NULL UNIQUE CHECK (code_hmac ~ '^[0-9a-f]{64}$'),
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          consumed_at timestamptz,
          device_id uuid UNIQUE REFERENCES v1_devices(device_id),
          revoked_at timestamptz,
          CHECK (expires_at > created_at),
          CHECK ((consumed_at IS NULL) = (device_id IS NULL)),
          CHECK (consumed_at IS NULL OR revoked_at IS NULL)
        )
    """)
    op.execute("CREATE INDEX v1_enrollment_codes_vehicle_idx"
               " ON v1_enrollment_codes (vehicle_id, created_at)")
    op.execute("""
        CREATE TABLE v1_enrollment_attempts (
          bucket text NOT NULL CHECK (length(bucket) BETWEEN 1 AND 80),
          slot timestamptz NOT NULL,
          attempts integer NOT NULL CHECK (attempts > 0),
          PRIMARY KEY (bucket, slot)
        )
    """)


def downgrade():
    op.execute("DROP TABLE v1_enrollment_attempts")
    op.execute("DROP TABLE v1_enrollment_codes")
