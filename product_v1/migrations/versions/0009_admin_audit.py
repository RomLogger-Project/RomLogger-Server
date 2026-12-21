"""W3 (#129): append-only audit of management API (Web Console) changes.

Revision ID: 0009_admin_audit
Revises: 0008_device_enrollment

- ``v1_admin_audit`` records who (SHA-256 of the Access subject, never an e-mail),
  what (action, target kind/id) and the result of every authenticated management
  change. No secret, pairing code, token, JWT, e-mail or free text is stored.
- Rows can neither be updated nor deleted (trigger reusing ``v1_mp_reject_mutation``
  from 0006). The management DB role only gets INSERT (product_v1/db_roles.py).

Purely additive: no existing table, row or migration is modified.
"""
from alembic import op

revision = "0009_admin_audit"
down_revision = "0008_device_enrollment"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_admin_audit (
          audit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          at timestamptz NOT NULL DEFAULT now(),
          subject_sha256 char(64) NOT NULL CHECK (subject_sha256 ~ '^[0-9a-f]{64}$'),
          action text NOT NULL CHECK (action ~ '^[a-z_]{1,32}(\\.[a-z_]{1,32}){1,2}$'),
          target_kind text NOT NULL CHECK (target_kind ~ '^[a-z_]{1,32}$'),
          target_id text CHECK (target_id IS NULL OR target_id ~ '^[0-9A-Za-z-]{1,64}$'),
          result text NOT NULL CHECK (result ~ '^(ok|(denied|error):[a-z_]{1,40})$')
        )
    """)
    op.execute("CREATE INDEX v1_admin_audit_at_idx ON v1_admin_audit (at)")
    op.execute("""
        CREATE TRIGGER v1_admin_audit_immutable BEFORE UPDATE OR DELETE ON v1_admin_audit
        FOR EACH ROW EXECUTE FUNCTION v1_mp_reject_mutation()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: v1_admin_audit is audit history")
