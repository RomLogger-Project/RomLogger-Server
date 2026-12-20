"""#71 S3-C: Server-led measurement plans, explicit approval and simulated delivery.

Revision ID: 0006_measurement_plans
Revises: 0004_sensor_observations (child branch; the S2-S4 coordinator re-links
         this to 0005 when integrating, see server_s2_s4_shared_contracts.md §6)

Additive only:
- ``v1_measurement_plans``: immutable metadata for a measurement plan revision
  (the plan content itself stays in the existing ``v1_plan_revisions.plan_payload``).
- ``v1_plan_decisions``: append-only explicit human decisions (approved /
  rejected / revoked). An approval links one exact plan revision + content hash
  to one existing ``v1_approval_scopes`` row.
- ``v1_devices.plan_delivery_mode``: NULL (default for every existing and new
  device) means measurement plans are NEVER delivered. The only other value is
  ``simulated`` (mock clients in tests). There is intentionally no value that
  enables a real in-vehicle dynamic plan change.
- Immutability triggers: a plan revision's identity/content and the plan
  metadata/decision rows cannot be updated or deleted.

No existing row, PoC table, raw observation or credential is rewritten.
"""
from alembic import op

revision = "0006_measurement_plans"
down_revision = "0004_sensor_observations"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE v1_devices ADD COLUMN plan_delivery_mode text
        CONSTRAINT v1_devices_plan_delivery_mode_check
        CHECK (plan_delivery_mode IN ('simulated'))
    """)
    op.execute("""
        CREATE TABLE v1_measurement_plans (
          plan_revision_id uuid PRIMARY KEY
            REFERENCES v1_plan_revisions(plan_revision_id),
          task_id uuid NOT NULL REFERENCES v1_tasks(task_id),
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          base_plan_revision_id uuid REFERENCES v1_plan_revisions(plan_revision_id),
          capability_snapshot_id uuid REFERENCES v1_capability_snapshots(snapshot_id),
          created_by text NOT NULL CHECK (char_length(created_by) BETWEEN 1 AND 256),
          purpose text NOT NULL CHECK (char_length(purpose) BETWEEN 1 AND 500),
          content_hash char(64) NOT NULL,
          validation jsonb NOT NULL,
          validation_ok boolean NOT NULL,
          draft_expires_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CHECK (draft_expires_at > created_at)
        )
    """)
    op.execute("""
        CREATE INDEX ix_v1_measurement_plans_vehicle
        ON v1_measurement_plans(vehicle_id, created_at DESC)
    """)
    op.execute("""
        CREATE TABLE v1_plan_decisions (
          decision_id uuid PRIMARY KEY,
          plan_revision_id uuid NOT NULL
            REFERENCES v1_measurement_plans(plan_revision_id),
          decision text NOT NULL CHECK (decision IN ('approved','rejected','revoked')),
          decided_by text NOT NULL CHECK (char_length(decided_by) BETWEEN 1 AND 256),
          approval_scope_id uuid REFERENCES v1_approval_scopes(approval_scope_id),
          content_hash char(64) NOT NULL,
          reason text CHECK (reason IS NULL OR char_length(reason) <= 500),
          decided_at timestamptz NOT NULL DEFAULT now(),
          CHECK ((decision = 'rejected') = (approval_scope_id IS NULL))
        )
    """)
    # At most ONE terminal human decision (approved or rejected) per revision,
    # and at most one revocation.
    op.execute("""
        CREATE UNIQUE INDEX uq_v1_plan_decision_terminal
        ON v1_plan_decisions(plan_revision_id) WHERE decision IN ('approved','rejected')
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_v1_plan_decision_revoked
        ON v1_plan_decisions(plan_revision_id) WHERE decision = 'revoked'
    """)
    op.execute("""
        CREATE FUNCTION v1_mp_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'immutable row in %', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
        END $$
    """)
    for table in ("v1_measurement_plans", "v1_plan_decisions"):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION v1_mp_reject_mutation()
        """)
    # A plan revision's identity and content never change after creation
    # (server_detailed_design: commands link to an immutable plan revision).
    op.execute("""
        CREATE FUNCTION v1_plan_revision_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' OR NEW.task_id IS DISTINCT FROM OLD.task_id
             OR NEW.revision_number IS DISTINCT FROM OLD.revision_number
             OR NEW.plan_payload IS DISTINCT FROM OLD.plan_payload THEN
            RAISE EXCEPTION 'immutable plan revision'
              USING ERRCODE = 'restrict_violation';
          END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER v1_plan_revisions_immutable BEFORE UPDATE OR DELETE
        ON v1_plan_revisions FOR EACH ROW EXECUTE FUNCTION v1_plan_revision_immutable()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: plan approvals are audit history")
