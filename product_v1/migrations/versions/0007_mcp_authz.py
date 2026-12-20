"""#70 (S3-B): server-side grants for the authenticated product MCP.

Revision ID: 0007_mcp_authz
Revises: 0004_sensor_observations  (child branch; the S2-S4 integrator relinks
         this to 0006_measurement_plans, see docs/interfaces/server_s2_s4_shared_contracts.md §6)

Design (contract §2):
- A verified OAuth access token only tells us WHO the caller is (``subject``
  = ``<issuer>|<sub>``). Roles and vehicle scope come exclusively from these
  tables; token claims and request bodies never grant anything.
- No row == no access (fail closed). ``disabled_at`` revokes a subject
  immediately without deleting its history.
- Every grant change is appended to ``v1_mcp_grant_audit`` (who/what/when),
  never updated or deleted by the application.
- Only roles that exist in ``product_v1.principal.ROLES`` are accepted.

Purely additive: no existing table, constraint or migration is modified.
"""
from alembic import op

revision = "0007_mcp_authz"
down_revision = "0004_sensor_observations"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_mcp_subjects (
          subject text PRIMARY KEY CHECK (length(subject) BETWEEN 3 AND 512),
          label text CHECK (label IS NULL OR length(label) <= 200),
          created_at timestamptz NOT NULL DEFAULT now(),
          disabled_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE v1_mcp_role_grants (
          subject text NOT NULL REFERENCES v1_mcp_subjects(subject) ON DELETE CASCADE,
          role text NOT NULL CHECK (role IN ('reader','planner','approver','admin')),
          granted_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (subject, role)
        )
    """)
    op.execute("""
        CREATE TABLE v1_mcp_vehicle_grants (
          subject text NOT NULL REFERENCES v1_mcp_subjects(subject) ON DELETE CASCADE,
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id) ON DELETE CASCADE,
          granted_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (subject, vehicle_id)
        )
    """)
    op.execute("""
        CREATE TABLE v1_mcp_grant_audit (
          audit_id bigserial PRIMARY KEY,
          at timestamptz NOT NULL DEFAULT now(),
          actor text NOT NULL CHECK (length(actor) BETWEEN 1 AND 200),
          action text NOT NULL CHECK (action IN (
            'add_subject','disable_subject','enable_subject',
            'grant_role','revoke_role','grant_vehicle','revoke_vehicle')),
          subject text NOT NULL,
          detail jsonb NOT NULL DEFAULT '{}'::jsonb
        )
    """)
    op.execute("CREATE INDEX v1_mcp_grant_audit_subject_idx ON v1_mcp_grant_audit (subject, at)")


def downgrade():
    op.execute("DROP TABLE v1_mcp_grant_audit")
    op.execute("DROP TABLE v1_mcp_vehicle_grants")
    op.execute("DROP TABLE v1_mcp_role_grants")
    op.execute("DROP TABLE v1_mcp_subjects")
