"""S12 #76 #94: display preset delivery, separate from measurement commands.

Revision ID: 0011_display_requests
Revises: 0010_command_resolutions

- ``v1_display_requests``: one request to show one preset on one device. Its content
  (target, preset, link, expiry) is immutable; only the progress columns change. At most
  one open (queued/held) request per device: a newer one supersedes it.
- ``v1_display_reports``: append-only device reports, idempotent by ``report_id``.

Purely additive: no existing table, row or migration is modified.
"""
from alembic import op

revision = "0011_display_requests"
down_revision = "0010_command_resolutions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_display_requests (
          display_request_id uuid PRIMARY KEY,
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          device_id uuid NOT NULL REFERENCES v1_devices(device_id),
          source text NOT NULL CHECK (source IN ('built_in','custom')),
          preset_id text NOT NULL CHECK (preset_id ~ '^[a-z0-9_.-]{1,64}$'),
          preset_version integer NOT NULL CHECK (preset_version > 0),
          preset jsonb NOT NULL,
          content_hash char(64) NOT NULL,
          after_plan_revision_id uuid REFERENCES v1_plan_revisions(plan_revision_id),
          requested_by text NOT NULL CHECK (char_length(requested_by) BETWEEN 1 AND 256),
          issued_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          status text NOT NULL DEFAULT 'queued' CHECK (status IN (
            'queued','held','applied','rejected','failed','expired','superseded','cancelled')),
          status_reason text CHECK (status_reason ~ '^[a-z0-9_.:-]{1,128}$'),
          fetched_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (expires_at > issued_at)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_v1_display_open_device
        ON v1_display_requests(device_id) WHERE status IN ('queued','held')
    """)
    op.execute("""
        CREATE INDEX ix_v1_display_requests_vehicle
        ON v1_display_requests(vehicle_id, issued_at DESC)
    """)
    op.execute("""
        CREATE TABLE v1_display_reports (
          report_id uuid PRIMARY KEY,
          display_request_id uuid NOT NULL
            REFERENCES v1_display_requests(display_request_id),
          device_id uuid NOT NULL REFERENCES v1_devices(device_id),
          state text NOT NULL CHECK (state IN ('held','applied','rejected','failed','expired')),
          reported_at timestamptz NOT NULL,
          received_at timestamptz NOT NULL DEFAULT now(),
          content_hash char(64) NOT NULL,
          payload jsonb NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX ix_v1_display_reports_request
        ON v1_display_reports(display_request_id, received_at)
    """)
    op.execute("""
        CREATE INDEX ix_v1_display_reports_device
        ON v1_display_reports(device_id, reported_at DESC)
    """)
    op.execute("""
        CREATE FUNCTION v1_display_request_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE'
             OR (NEW.display_request_id, NEW.vehicle_id, NEW.device_id, NEW.source,
                 NEW.preset_id, NEW.preset_version, NEW.preset, NEW.content_hash,
                 NEW.after_plan_revision_id, NEW.requested_by, NEW.issued_at, NEW.expires_at)
                IS DISTINCT FROM
                (OLD.display_request_id, OLD.vehicle_id, OLD.device_id, OLD.source,
                 OLD.preset_id, OLD.preset_version, OLD.preset, OLD.content_hash,
                 OLD.after_plan_revision_id, OLD.requested_by, OLD.issued_at, OLD.expires_at) THEN
            RAISE EXCEPTION 'immutable display request' USING ERRCODE = 'restrict_violation';
          END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER v1_display_requests_immutable BEFORE UPDATE OR DELETE
        ON v1_display_requests FOR EACH ROW EXECUTE FUNCTION v1_display_request_immutable()
    """)
    op.execute("""
        CREATE TRIGGER v1_display_reports_immutable BEFORE UPDATE OR DELETE
        ON v1_display_reports FOR EACH ROW EXECUTE FUNCTION v1_mp_reject_mutation()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: display requests and reports are audit history")
