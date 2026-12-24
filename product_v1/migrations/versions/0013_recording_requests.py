"""Request to start recording on one device (docs/interfaces/recording_start_v1.md).

Revision ID: 0013_recording_requests
Revises: 0012_logger_definitions

- ``v1_recording_requests``: one short-lived request to start recording. Target, requester
  and times are immutable; only the progress columns change. At most one open
  (queued/waiting_ecu) request per device.
- ``v1_recording_reports``: append-only device reports, idempotent by ``report_id``.

Purely additive: no existing table, row or migration is modified.
"""
from alembic import op

revision = "0013_recording_requests"
down_revision = "0012_logger_definitions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE v1_recording_requests (
          recording_request_id uuid PRIMARY KEY,
          vehicle_id uuid NOT NULL REFERENCES v1_vehicles(vehicle_id),
          device_id uuid NOT NULL REFERENCES v1_devices(device_id),
          requested_by text NOT NULL CHECK (char_length(requested_by) BETWEEN 1 AND 256),
          issued_at timestamptz NOT NULL,
          expires_at timestamptz NOT NULL,
          status text NOT NULL DEFAULT 'queued' CHECK (status IN (
            'queued','waiting_ecu','started','rejected','failed','expired')),
          status_reason text CHECK (status_reason ~ '^[a-z0-9_.:-]{1,128}$'),
          run_id uuid,
          fetched_at timestamptz,
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (expires_at > issued_at),
          CHECK (status <> 'started' OR run_id IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_v1_recording_open_device
        ON v1_recording_requests(device_id) WHERE status IN ('queued','waiting_ecu')
    """)
    op.execute("""
        CREATE INDEX ix_v1_recording_requests_vehicle
        ON v1_recording_requests(vehicle_id, issued_at DESC)
    """)
    op.execute("""
        CREATE TABLE v1_recording_reports (
          report_id uuid PRIMARY KEY,
          recording_request_id uuid NOT NULL
            REFERENCES v1_recording_requests(recording_request_id),
          device_id uuid NOT NULL REFERENCES v1_devices(device_id),
          state text NOT NULL CHECK (state IN
            ('waiting_ecu','started','rejected','failed','expired')),
          reported_at timestamptz NOT NULL,
          received_at timestamptz NOT NULL DEFAULT now(),
          content_hash char(64) NOT NULL,
          payload jsonb NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX ix_v1_recording_reports_request
        ON v1_recording_reports(recording_request_id, received_at)
    """)
    op.execute("""
        CREATE FUNCTION v1_recording_request_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE'
             OR (NEW.recording_request_id, NEW.vehicle_id, NEW.device_id, NEW.requested_by,
                 NEW.issued_at, NEW.expires_at)
                IS DISTINCT FROM
                (OLD.recording_request_id, OLD.vehicle_id, OLD.device_id, OLD.requested_by,
                 OLD.issued_at, OLD.expires_at) THEN
            RAISE EXCEPTION 'immutable recording request' USING ERRCODE = 'restrict_violation';
          END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER v1_recording_requests_immutable BEFORE UPDATE OR DELETE
        ON v1_recording_requests FOR EACH ROW EXECUTE FUNCTION v1_recording_request_immutable()
    """)
    op.execute("""
        CREATE TRIGGER v1_recording_reports_immutable BEFORE UPDATE OR DELETE
        ON v1_recording_reports FOR EACH ROW EXECUTE FUNCTION v1_mp_reject_mutation()
    """)


def downgrade():
    raise RuntimeError("No automatic downgrade: recording requests and reports are audit history")
