"""Owner-registered RomRaider logger definitions, delivered to the vehicle's devices.

Revision ID: 0012_logger_definitions
Revises: 0011_display_requests

One row per registration. A vehicle has at most one current row (``ended_at IS NULL``).
Replacing or removing a definition ends the row and erases its content (third-party file);
hash, size and times remain as history. Nothing else in a row can change.

Purely additive: no existing table, row or migration is modified.
"""
from alembic import op

revision = "0012_logger_definitions"
down_revision = "0011_display_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_logger_definitions (
          definition_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
          size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 8388608),
          file_label text NOT NULL CHECK (char_length(file_label) BETWEEN 1 AND 128),
          definition_version text CHECK (char_length(definition_version) BETWEEN 1 AND 64),
          content bytea,
          registered_at timestamptz NOT NULL DEFAULT now(),
          ended_at timestamptz,
          CHECK ((ended_at IS NULL) = (content IS NOT NULL)),
          CHECK (content IS NULL OR octet_length(content) = size_bytes)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_v1_logger_definitions_current
        ON v1_logger_definitions(vehicle_id) WHERE ended_at IS NULL
    """)
    op.execute("""
        CREATE FUNCTION v1_logger_definition_end_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' OR OLD.ended_at IS NOT NULL OR NEW.ended_at IS NULL
             OR (NEW.definition_id, NEW.vehicle_id, NEW.sha256, NEW.size_bytes, NEW.file_label,
                 NEW.definition_version, NEW.registered_at)
                IS DISTINCT FROM
                (OLD.definition_id, OLD.vehicle_id, OLD.sha256, OLD.size_bytes, OLD.file_label,
                 OLD.definition_version, OLD.registered_at) THEN
            RAISE EXCEPTION 'logger definition can only be ended'
              USING ERRCODE = 'restrict_violation';
          END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER v1_logger_definitions_end_only BEFORE UPDATE OR DELETE
        ON v1_logger_definitions FOR EACH ROW EXECUTE FUNCTION v1_logger_definition_end_only()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: registered logger definitions would be lost")
