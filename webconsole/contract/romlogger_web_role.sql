-- RomLogger Web Console: least-privilege read role (PROPOSAL / Lab and test use only).
--
-- Target schema: zawa356/RomRaiderServer main d20e08572d8e20893ba53e2a975e875c1d07b07f
--                (alembic head 0008_device_enrollment). Also valid at 0009_admin_audit:
--                0009 only adds v1_admin_audit, which this role deliberately cannot read
--                (management data goes through the admin API, never this role).
-- Needs 0021_segment_summary or later (v1_value_buckets, v1_segment_summary).
-- Applying this to the production database is a SEPARATE, owner-approved change.
-- See docs/db-read-contract.md for the column list, the reasons, and the
-- privileges this role must NOT have (the app verifies them at runtime and
-- refuses to serve data when it finds any of them: fail closed).
--
-- Run as the database owner. The password is set separately, e.g. from psql:
--   \password romlogger_web
-- (never put the password in this file or in a shell history).
--
-- Idempotent: safe to run again after a Server migration that keeps these columns.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'romlogger_web') THEN
    CREATE ROLE romlogger_web LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
      NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 5;
  END IF;
END $$;

ALTER ROLE romlogger_web LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
  NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 5;
ALTER ROLE romlogger_web SET default_transaction_read_only = on;
ALTER ROLE romlogger_web SET statement_timeout = '5s';
ALTER ROLE romlogger_web SET idle_in_transaction_session_timeout = '30s';

-- Start from nothing on every public table, then grant the explicit column list.
DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM romlogger_web', t.tablename);
  END LOOP;
END $$;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM romlogger_web;
REVOKE CREATE ON SCHEMA public FROM romlogger_web;
GRANT USAGE ON SCHEMA public TO romlogger_web;
DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO romlogger_web', current_database());
  EXECUTE format('REVOKE CREATE ON DATABASE %I FROM romlogger_web', current_database());
END $$;

GRANT SELECT (version_num) ON public.v1_alembic_version TO romlogger_web;
GRANT SELECT (vehicle_id, display_name, created_at, removed_at) ON public.v1_vehicles TO romlogger_web;
-- v1_devices: token_sha256 and plan_delivery_mode are deliberately NOT granted.
GRANT SELECT (device_id, vehicle_id, revoked_at, created_at, display_name, registered_by) ON public.v1_devices TO romlogger_web;
GRANT SELECT (user_id, vehicle_id, role, show_position, allow_ai, expires_at, created_at)
  ON public.v1_vehicle_access TO romlogger_web;
GRANT SELECT (device_id, vehicle_id, reported_at, received_at, state)
  ON public.v1_device_status TO romlogger_web;
GRANT SELECT (profile_revision_id, device_id, vehicle_id, payload, created_at)
  ON public.v1_profile_revisions TO romlogger_web;
GRANT SELECT (run_id, device_id, vehicle_id, created_at) ON public.v1_runs TO romlogger_web;
GRANT SELECT (segment_id, run_id, profile_revision_id, created_at)
  ON public.v1_segments TO romlogger_web;
GRANT SELECT (segment_id, source_kind, sensor_kind, vehicle_id, run_id, n, first_at, last_at,
  first_received, last_received) ON public.v1_segment_summary TO romlogger_web;
-- v1_records: content_hash / ingest_seq are not needed. payload is needed only for
-- event_type of gap/event records (the app reads payload->>'event_type' only).
GRANT SELECT (record_id, device_id, vehicle_id, run_id, segment_id, kind, sequence,
  captured_at, source_kind, sensor_kind, profile_revision_id, payload, received_at)
  ON public.v1_records TO romlogger_web;
GRANT SELECT (record_id, parameter_id, value) ON public.v1_values TO romlogger_web;
-- Ten-second summaries: the drive checks decide from these which records to read (0020).
GRANT SELECT (segment_id, parameter_id, synthetic, bucket_start, run_id, profile_revision_id, n, lo, hi,
  first_at, last_at) ON public.v1_value_buckets TO romlogger_web;
GRANT SELECT (snapshot_id, device_id, vehicle_id, logger_version, observed_at, created_at)
  ON public.v1_capability_snapshots TO romlogger_web;
GRANT SELECT (snapshot_id, parameter_id, name, unit, availability)
  ON public.v1_capability_parameters TO romlogger_web;
