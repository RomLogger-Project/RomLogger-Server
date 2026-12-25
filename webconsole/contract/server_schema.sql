-- Schema-only snapshot of RomLogger Server at 0022_run_time_index
-- (product_v1 migrate upgrade, pg_dump --schema-only --no-owner --no-privileges, PostgreSQL 16).
-- Used ONLY to build isolated test databases. Never apply to a production database.
--
-- PostgreSQL database dump
--

-- Dumped from database version 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1)
-- Dumped by pg_dump version 16.16 (Ubuntu 16.16-0ubuntu0.24.04.1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: v1_display_request_immutable(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.v1_display_request_immutable() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
        END $$;


--
-- Name: v1_logger_definition_end_only(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.v1_logger_definition_end_only() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
        END $$;


--
-- Name: v1_mp_reject_mutation(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.v1_mp_reject_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
          RAISE EXCEPTION 'immutable row in %', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
        END $$;


--
-- Name: v1_plan_revision_immutable(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.v1_plan_revision_immutable() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
          IF TG_OP = 'DELETE' OR NEW.task_id IS DISTINCT FROM OLD.task_id
             OR NEW.revision_number IS DISTINCT FROM OLD.revision_number
             OR NEW.plan_payload IS DISTINCT FROM OLD.plan_payload THEN
            RAISE EXCEPTION 'immutable plan revision'
              USING ERRCODE = 'restrict_violation';
          END IF;
          RETURN NEW;
        END $$;


--
-- Name: v1_recording_request_immutable(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.v1_recording_request_immutable() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
        END $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: v1_admin_audit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_admin_audit (
    audit_id uuid DEFAULT gen_random_uuid() NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    subject_sha256 character(64) NOT NULL,
    action text NOT NULL,
    target_kind text NOT NULL,
    target_id text,
    result text NOT NULL,
    CONSTRAINT v1_admin_audit_action_check CHECK ((action ~ '^[a-z_]{1,32}(\.[a-z_]{1,32}){1,2}$'::text)),
    CONSTRAINT v1_admin_audit_result_check CHECK ((result ~ '^(ok|(denied|error):[a-z_]{1,40})$'::text)),
    CONSTRAINT v1_admin_audit_subject_sha256_check CHECK ((subject_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT v1_admin_audit_target_id_check CHECK (((target_id IS NULL) OR (target_id ~ '^[0-9A-Za-z-]{1,64}$'::text))),
    CONSTRAINT v1_admin_audit_target_kind_check CHECK ((target_kind ~ '^[a-z_]{1,32}$'::text))
);


--
-- Name: v1_alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: v1_approval_scopes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_approval_scopes (
    approval_scope_id uuid NOT NULL,
    task_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    approved_by text NOT NULL,
    allowed_actions text[] NOT NULL,
    starts_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_approval_scopes_check CHECK ((expires_at > starts_at))
);


--
-- Name: v1_capability_parameters; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_capability_parameters (
    snapshot_id uuid NOT NULL,
    parameter_id text NOT NULL,
    name text NOT NULL,
    unit text NOT NULL,
    availability text NOT NULL,
    evidence text,
    CONSTRAINT v1_capability_parameters_availability_check CHECK ((availability = ANY (ARRAY['defined'::text, 'possibly_supported'::text, 'verified_readable'::text, 'unsupported'::text, 'unknown'::text])))
);


--
-- Name: v1_capability_snapshots; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_capability_snapshots (
    snapshot_id uuid NOT NULL,
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    logger_version text NOT NULL,
    definition_fingerprint text NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v1_command_reports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_command_reports (
    report_id uuid NOT NULL,
    command_id uuid NOT NULL,
    device_id uuid NOT NULL,
    state text NOT NULL,
    reported_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL
);


--
-- Name: v1_command_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_command_requests (
    command_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    device_id uuid NOT NULL,
    task_id uuid NOT NULL,
    plan_revision_id uuid NOT NULL,
    approval_scope_id uuid NOT NULL,
    action text NOT NULL,
    expected_profile_revision_id uuid,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    lease_until timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_command_requests_action_check CHECK ((action = ANY (ARRAY['apply_measurement_plan'::text, 'suspend_ai_changes'::text, 'restore_basic_logging'::text, 'request_local_recovery'::text]))),
    CONSTRAINT v1_command_requests_check CHECK ((expires_at > issued_at)),
    CONSTRAINT v1_command_requests_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'leased'::text, 'received'::text, 'rejected'::text, 'applying'::text, 'applied_unverified'::text, 'verified'::text, 'failed'::text, 'expired'::text, 'cancelled'::text, 'unknown'::text])))
);


--
-- Name: v1_command_resolutions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_command_resolutions (
    resolution_id uuid DEFAULT gen_random_uuid() NOT NULL,
    command_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    device_id uuid NOT NULL,
    previous_status text NOT NULL,
    resolved_status text NOT NULL,
    reason text NOT NULL,
    device_state_checked boolean NOT NULL,
    resolved_by text NOT NULL,
    resolved_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_command_resolutions_device_state_checked_check CHECK (device_state_checked),
    CONSTRAINT v1_command_resolutions_previous_status_check CHECK ((previous_status = ANY (ARRAY['unknown'::text, 'received'::text, 'applying'::text, 'applied_unverified'::text]))),
    CONSTRAINT v1_command_resolutions_reason_check CHECK (((char_length(reason) >= 1) AND (char_length(reason) <= 500))),
    CONSTRAINT v1_command_resolutions_resolved_by_check CHECK (((char_length(resolved_by) >= 1) AND (char_length(resolved_by) <= 256))),
    CONSTRAINT v1_command_resolutions_resolved_status_check CHECK ((resolved_status = ANY (ARRAY['failed'::text, 'cancelled'::text])))
);


--
-- Name: v1_device_status; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_device_status (
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    reported_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    state jsonb NOT NULL
);


--
-- Name: v1_devices; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_devices (
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    token_sha256 character(64) NOT NULL,
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    plan_delivery_mode text,
    display_name text,
    registered_by text,
    CONSTRAINT v1_devices_plan_delivery_mode_check CHECK ((plan_delivery_mode = 'simulated'::text))
);


--
-- Name: v1_display_reports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_display_reports (
    report_id uuid NOT NULL,
    display_request_id uuid NOT NULL,
    device_id uuid NOT NULL,
    state text NOT NULL,
    reported_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT v1_display_reports_state_check CHECK ((state = ANY (ARRAY['held'::text, 'applied'::text, 'rejected'::text, 'failed'::text, 'expired'::text])))
);


--
-- Name: v1_display_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_display_requests (
    display_request_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    device_id uuid NOT NULL,
    source text NOT NULL,
    preset_id text NOT NULL,
    preset_version integer NOT NULL,
    preset jsonb NOT NULL,
    content_hash character(64) NOT NULL,
    after_plan_revision_id uuid,
    requested_by text NOT NULL,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    status_reason text,
    fetched_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_display_requests_check CHECK ((expires_at > issued_at)),
    CONSTRAINT v1_display_requests_preset_id_check CHECK ((preset_id ~ '^[a-z0-9_.-]{1,64}$'::text)),
    CONSTRAINT v1_display_requests_preset_version_check CHECK ((preset_version > 0)),
    CONSTRAINT v1_display_requests_requested_by_check CHECK (((char_length(requested_by) >= 1) AND (char_length(requested_by) <= 256))),
    CONSTRAINT v1_display_requests_source_check CHECK ((source = ANY (ARRAY['built_in'::text, 'custom'::text]))),
    CONSTRAINT v1_display_requests_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'held'::text, 'applied'::text, 'rejected'::text, 'failed'::text, 'expired'::text, 'superseded'::text, 'cancelled'::text]))),
    CONSTRAINT v1_display_requests_status_reason_check CHECK ((status_reason ~ '^[a-z0-9_.:-]{1,128}$'::text))
);


--
-- Name: v1_enrollment_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_enrollment_attempts (
    bucket text NOT NULL,
    slot timestamp with time zone NOT NULL,
    attempts integer NOT NULL,
    CONSTRAINT v1_enrollment_attempts_attempts_check CHECK ((attempts > 0)),
    CONSTRAINT v1_enrollment_attempts_bucket_check CHECK (((length(bucket) >= 1) AND (length(bucket) <= 80)))
);


--
-- Name: v1_enrollment_codes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_enrollment_codes (
    enrollment_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    code_hmac character(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    device_id uuid,
    revoked_at timestamp with time zone,
    issued_by text,
    CONSTRAINT v1_enrollment_codes_check CHECK ((expires_at > created_at)),
    CONSTRAINT v1_enrollment_codes_check1 CHECK (((consumed_at IS NULL) = (device_id IS NULL))),
    CONSTRAINT v1_enrollment_codes_check2 CHECK (((consumed_at IS NULL) OR (revoked_at IS NULL))),
    CONSTRAINT v1_enrollment_codes_code_hmac_check CHECK ((code_hmac ~ '^[0-9a-f]{64}$'::text))
);


--
-- Name: v1_ingest_clock; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_ingest_clock (
    vehicle_id uuid NOT NULL,
    last_seq bigint DEFAULT 0 NOT NULL
);


--
-- Name: v1_latest_values; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_latest_values (
    vehicle_id uuid NOT NULL,
    parameter_id text NOT NULL,
    synthetic boolean NOT NULL,
    record_id uuid NOT NULL,
    captured_at timestamp with time zone NOT NULL,
    ingest_seq bigint NOT NULL
);


--
-- Name: v1_logger_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_logger_definitions (
    definition_id uuid DEFAULT gen_random_uuid() NOT NULL,
    vehicle_id uuid NOT NULL,
    sha256 character(64) NOT NULL,
    size_bytes integer NOT NULL,
    file_label text NOT NULL,
    definition_version text,
    content bytea,
    registered_at timestamp with time zone DEFAULT now() NOT NULL,
    ended_at timestamp with time zone,
    CONSTRAINT v1_logger_definitions_check CHECK (((ended_at IS NULL) = (content IS NOT NULL))),
    CONSTRAINT v1_logger_definitions_check1 CHECK (((content IS NULL) OR (octet_length(content) = size_bytes))),
    CONSTRAINT v1_logger_definitions_definition_version_check CHECK (((char_length(definition_version) >= 1) AND (char_length(definition_version) <= 64))),
    CONSTRAINT v1_logger_definitions_file_label_check CHECK (((char_length(file_label) >= 1) AND (char_length(file_label) <= 128))),
    CONSTRAINT v1_logger_definitions_sha256_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT v1_logger_definitions_size_bytes_check CHECK (((size_bytes >= 1) AND (size_bytes <= 8388608)))
);


--
-- Name: v1_mcp_grant_audit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_mcp_grant_audit (
    audit_id bigint NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    subject text NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT v1_mcp_grant_audit_action_check CHECK ((action = ANY (ARRAY['add_subject'::text, 'disable_subject'::text, 'enable_subject'::text, 'grant_role'::text, 'revoke_role'::text, 'grant_vehicle'::text, 'revoke_vehicle'::text]))),
    CONSTRAINT v1_mcp_grant_audit_actor_check CHECK (((length(actor) >= 1) AND (length(actor) <= 200)))
);


--
-- Name: v1_mcp_grant_audit_audit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.v1_mcp_grant_audit_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: v1_mcp_grant_audit_audit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.v1_mcp_grant_audit_audit_id_seq OWNED BY public.v1_mcp_grant_audit.audit_id;


--
-- Name: v1_mcp_role_grants; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_mcp_role_grants (
    subject text NOT NULL,
    role text NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_mcp_role_grants_role_check CHECK ((role = ANY (ARRAY['reader'::text, 'planner'::text, 'approver'::text, 'admin'::text])))
);


--
-- Name: v1_mcp_subjects; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_mcp_subjects (
    subject text NOT NULL,
    label text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    disabled_at timestamp with time zone,
    CONSTRAINT v1_mcp_subjects_label_check CHECK (((label IS NULL) OR (length(label) <= 200))),
    CONSTRAINT v1_mcp_subjects_subject_check CHECK (((length(subject) >= 3) AND (length(subject) <= 512)))
);


--
-- Name: v1_mcp_vehicle_grants; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_mcp_vehicle_grants (
    subject text NOT NULL,
    vehicle_id uuid NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v1_measurement_plans; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_measurement_plans (
    plan_revision_id uuid NOT NULL,
    task_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    base_plan_revision_id uuid,
    capability_snapshot_id uuid,
    created_by text NOT NULL,
    purpose text NOT NULL,
    content_hash character(64) NOT NULL,
    validation jsonb NOT NULL,
    validation_ok boolean NOT NULL,
    draft_expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_measurement_plans_check CHECK ((draft_expires_at > created_at)),
    CONSTRAINT v1_measurement_plans_created_by_check CHECK (((char_length(created_by) >= 1) AND (char_length(created_by) <= 256))),
    CONSTRAINT v1_measurement_plans_purpose_check CHECK (((char_length(purpose) >= 1) AND (char_length(purpose) <= 500)))
);


--
-- Name: v1_plan_decisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_plan_decisions (
    decision_id uuid NOT NULL,
    plan_revision_id uuid NOT NULL,
    decision text NOT NULL,
    decided_by text NOT NULL,
    approval_scope_id uuid,
    content_hash character(64) NOT NULL,
    reason text,
    decided_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_plan_decisions_check CHECK (((decision = 'rejected'::text) = (approval_scope_id IS NULL))),
    CONSTRAINT v1_plan_decisions_decided_by_check CHECK (((char_length(decided_by) >= 1) AND (char_length(decided_by) <= 256))),
    CONSTRAINT v1_plan_decisions_decision_check CHECK ((decision = ANY (ARRAY['approved'::text, 'rejected'::text, 'revoked'::text]))),
    CONSTRAINT v1_plan_decisions_reason_check CHECK (((reason IS NULL) OR (char_length(reason) <= 500)))
);


--
-- Name: v1_plan_revisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_plan_revisions (
    plan_revision_id uuid NOT NULL,
    task_id uuid NOT NULL,
    revision_number integer NOT NULL,
    plan_payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_plan_revisions_revision_number_check CHECK ((revision_number > 0))
);


--
-- Name: v1_profile_revisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_profile_revisions (
    profile_revision_id uuid NOT NULL,
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    payload jsonb NOT NULL,
    content_hash character(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v1_reconciliations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_reconciliations (
    reconcile_id bigint NOT NULL,
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    client_state_revision text NOT NULL,
    reported_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL
);


--
-- Name: v1_reconciliations_reconcile_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.v1_reconciliations_reconcile_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: v1_reconciliations_reconcile_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.v1_reconciliations_reconcile_id_seq OWNED BY public.v1_reconciliations.reconcile_id;


--
-- Name: v1_recording_reports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_recording_reports (
    report_id uuid NOT NULL,
    recording_request_id uuid NOT NULL,
    device_id uuid NOT NULL,
    state text NOT NULL,
    reported_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL,
    CONSTRAINT v1_recording_reports_state_check CHECK ((state = ANY (ARRAY['waiting_ecu'::text, 'started'::text, 'rejected'::text, 'failed'::text, 'expired'::text])))
);


--
-- Name: v1_recording_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_recording_requests (
    recording_request_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    device_id uuid NOT NULL,
    requested_by text NOT NULL,
    issued_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    status_reason text,
    run_id uuid,
    fetched_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_recording_requests_check CHECK ((expires_at > issued_at)),
    CONSTRAINT v1_recording_requests_check1 CHECK (((status <> 'started'::text) OR (run_id IS NOT NULL))),
    CONSTRAINT v1_recording_requests_requested_by_check CHECK (((char_length(requested_by) >= 1) AND (char_length(requested_by) <= 256))),
    CONSTRAINT v1_recording_requests_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'waiting_ecu'::text, 'started'::text, 'rejected'::text, 'failed'::text, 'expired'::text]))),
    CONSTRAINT v1_recording_requests_status_reason_check CHECK ((status_reason ~ '^[a-z0-9_.:-]{1,128}$'::text))
);


--
-- Name: v1_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_records (
    record_id uuid NOT NULL,
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    run_id uuid NOT NULL,
    segment_id uuid,
    kind text NOT NULL,
    sequence bigint,
    captured_at timestamp with time zone NOT NULL,
    source_kind text NOT NULL,
    profile_revision_id uuid,
    content_hash character(64) NOT NULL,
    payload jsonb NOT NULL,
    ingest_seq bigint NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    sensor_kind text,
    CONSTRAINT v1_records_kind_check CHECK ((kind = ANY (ARRAY['observation'::text, 'event'::text, 'gap'::text]))),
    CONSTRAINT v1_records_shape_check_v2 CHECK ((((kind = 'observation'::text) AND (sequence IS NOT NULL) AND (sequence >= 0) AND (profile_revision_id IS NOT NULL) AND (segment_id IS NOT NULL) AND (((COALESCE(sensor_kind, 'ecu'::text) = 'ecu'::text) AND (source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text]))) OR ((sensor_kind IS NOT NULL) AND (sensor_kind = ANY (ARRAY['gnss'::text, 'imu'::text])) AND (source_kind = ANY (ARRAY['device_sensor'::text, 'synthetic'::text]))))) OR ((kind = ANY (ARRAY['event'::text, 'gap'::text])) AND (sequence IS NULL) AND (profile_revision_id IS NULL) AND (sensor_kind IS NULL) AND (source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text, 'agent'::text]))))),
    CONSTRAINT v1_records_source_kind_check_v2 CHECK ((source_kind = ANY (ARRAY['ecu'::text, 'synthetic'::text, 'agent'::text, 'device_sensor'::text])))
)
WITH (autovacuum_vacuum_insert_scale_factor='0.02');


--
-- Name: v1_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_runs (
    run_id uuid NOT NULL,
    device_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v1_segment_summary; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_segment_summary (
    segment_id uuid NOT NULL,
    source_kind text NOT NULL,
    sensor_kind text NOT NULL,
    vehicle_id uuid NOT NULL,
    run_id uuid NOT NULL,
    n bigint NOT NULL,
    first_at timestamp with time zone NOT NULL,
    last_at timestamp with time zone NOT NULL,
    first_received timestamp with time zone NOT NULL,
    last_received timestamp with time zone NOT NULL
);


--
-- Name: v1_segments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_segments (
    segment_id uuid NOT NULL,
    run_id uuid NOT NULL,
    profile_revision_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v1_server_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_server_settings (
    key text NOT NULL,
    value jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_server_settings_key_check CHECK ((key ~ '^[a-z_]{1,40}$'::text))
);


--
-- Name: v1_tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_tasks (
    task_id uuid NOT NULL,
    vehicle_id uuid NOT NULL,
    state text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_tasks_state_check CHECK ((state = ANY (ARRAY['draft'::text, 'active'::text, 'paused'::text, 'completed'::text, 'cancelled'::text])))
);


--
-- Name: v1_value_buckets; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_value_buckets (
    segment_id uuid NOT NULL,
    parameter_id text NOT NULL,
    synthetic boolean NOT NULL,
    bucket_start timestamp with time zone NOT NULL,
    vehicle_id uuid NOT NULL,
    run_id uuid NOT NULL,
    profile_revision_id uuid NOT NULL,
    n integer NOT NULL,
    total double precision NOT NULL,
    lo double precision NOT NULL,
    hi double precision NOT NULL,
    first_at timestamp with time zone NOT NULL,
    last_at timestamp with time zone NOT NULL
);


--
-- Name: v1_values; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_values (
    record_id uuid NOT NULL,
    parameter_id text NOT NULL,
    value double precision NOT NULL,
    CONSTRAINT v1_values_value_check CHECK (((value > '-Infinity'::double precision) AND (value < 'Infinity'::double precision)))
)
WITH (autovacuum_vacuum_insert_scale_factor='0.02');


--
-- Name: v1_vehicle_access; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_vehicle_access (
    user_id text NOT NULL,
    vehicle_id uuid NOT NULL,
    role text NOT NULL,
    show_position boolean DEFAULT false NOT NULL,
    allow_ai boolean DEFAULT false NOT NULL,
    expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT v1_vehicle_access_role_check CHECK ((role = ANY (ARRAY['viewer'::text, 'manager'::text]))),
    CONSTRAINT v1_vehicle_access_user_id_check CHECK ((user_id ~ '^[0-9A-Za-z-]{1,64}$'::text))
);


--
-- Name: v1_vehicles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.v1_vehicles (
    vehicle_id uuid NOT NULL,
    display_name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    removed_at timestamp with time zone
);


--
-- Name: v1_mcp_grant_audit audit_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_grant_audit ALTER COLUMN audit_id SET DEFAULT nextval('public.v1_mcp_grant_audit_audit_id_seq'::regclass);


--
-- Name: v1_reconciliations reconcile_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_reconciliations ALTER COLUMN reconcile_id SET DEFAULT nextval('public.v1_reconciliations_reconcile_id_seq'::regclass);


--
-- Name: v1_admin_audit v1_admin_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_admin_audit
    ADD CONSTRAINT v1_admin_audit_pkey PRIMARY KEY (audit_id);


--
-- Name: v1_alembic_version v1_alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_alembic_version
    ADD CONSTRAINT v1_alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: v1_approval_scopes v1_approval_scopes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_approval_scopes
    ADD CONSTRAINT v1_approval_scopes_pkey PRIMARY KEY (approval_scope_id);


--
-- Name: v1_capability_parameters v1_capability_parameters_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_capability_parameters
    ADD CONSTRAINT v1_capability_parameters_pkey PRIMARY KEY (snapshot_id, parameter_id);


--
-- Name: v1_capability_snapshots v1_capability_snapshots_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_capability_snapshots
    ADD CONSTRAINT v1_capability_snapshots_pkey PRIMARY KEY (snapshot_id);


--
-- Name: v1_command_reports v1_command_reports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_reports
    ADD CONSTRAINT v1_command_reports_pkey PRIMARY KEY (report_id);


--
-- Name: v1_command_requests v1_command_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_pkey PRIMARY KEY (command_id);


--
-- Name: v1_command_resolutions v1_command_resolutions_command_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_resolutions
    ADD CONSTRAINT v1_command_resolutions_command_id_key UNIQUE (command_id);


--
-- Name: v1_command_resolutions v1_command_resolutions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_resolutions
    ADD CONSTRAINT v1_command_resolutions_pkey PRIMARY KEY (resolution_id);


--
-- Name: v1_device_status v1_device_status_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_device_status
    ADD CONSTRAINT v1_device_status_pkey PRIMARY KEY (device_id);


--
-- Name: v1_devices v1_devices_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_devices
    ADD CONSTRAINT v1_devices_pkey PRIMARY KEY (device_id);


--
-- Name: v1_devices v1_devices_token_sha256_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_devices
    ADD CONSTRAINT v1_devices_token_sha256_key UNIQUE (token_sha256);


--
-- Name: v1_display_reports v1_display_reports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_reports
    ADD CONSTRAINT v1_display_reports_pkey PRIMARY KEY (report_id);


--
-- Name: v1_display_requests v1_display_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_requests
    ADD CONSTRAINT v1_display_requests_pkey PRIMARY KEY (display_request_id);


--
-- Name: v1_enrollment_attempts v1_enrollment_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_attempts
    ADD CONSTRAINT v1_enrollment_attempts_pkey PRIMARY KEY (bucket, slot);


--
-- Name: v1_enrollment_codes v1_enrollment_codes_code_hmac_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_codes
    ADD CONSTRAINT v1_enrollment_codes_code_hmac_key UNIQUE (code_hmac);


--
-- Name: v1_enrollment_codes v1_enrollment_codes_device_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_codes
    ADD CONSTRAINT v1_enrollment_codes_device_id_key UNIQUE (device_id);


--
-- Name: v1_enrollment_codes v1_enrollment_codes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_codes
    ADD CONSTRAINT v1_enrollment_codes_pkey PRIMARY KEY (enrollment_id);


--
-- Name: v1_ingest_clock v1_ingest_clock_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_ingest_clock
    ADD CONSTRAINT v1_ingest_clock_pkey PRIMARY KEY (vehicle_id);


--
-- Name: v1_latest_values v1_latest_values_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_latest_values
    ADD CONSTRAINT v1_latest_values_pkey PRIMARY KEY (vehicle_id, parameter_id, synthetic);


--
-- Name: v1_logger_definitions v1_logger_definitions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_logger_definitions
    ADD CONSTRAINT v1_logger_definitions_pkey PRIMARY KEY (definition_id);


--
-- Name: v1_mcp_grant_audit v1_mcp_grant_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_grant_audit
    ADD CONSTRAINT v1_mcp_grant_audit_pkey PRIMARY KEY (audit_id);


--
-- Name: v1_mcp_role_grants v1_mcp_role_grants_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_role_grants
    ADD CONSTRAINT v1_mcp_role_grants_pkey PRIMARY KEY (subject, role);


--
-- Name: v1_mcp_subjects v1_mcp_subjects_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_subjects
    ADD CONSTRAINT v1_mcp_subjects_pkey PRIMARY KEY (subject);


--
-- Name: v1_mcp_vehicle_grants v1_mcp_vehicle_grants_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_vehicle_grants
    ADD CONSTRAINT v1_mcp_vehicle_grants_pkey PRIMARY KEY (subject, vehicle_id);


--
-- Name: v1_measurement_plans v1_measurement_plans_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_pkey PRIMARY KEY (plan_revision_id);


--
-- Name: v1_plan_decisions v1_plan_decisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_decisions
    ADD CONSTRAINT v1_plan_decisions_pkey PRIMARY KEY (decision_id);


--
-- Name: v1_plan_revisions v1_plan_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_revisions
    ADD CONSTRAINT v1_plan_revisions_pkey PRIMARY KEY (plan_revision_id);


--
-- Name: v1_plan_revisions v1_plan_revisions_task_id_revision_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_revisions
    ADD CONSTRAINT v1_plan_revisions_task_id_revision_number_key UNIQUE (task_id, revision_number);


--
-- Name: v1_profile_revisions v1_profile_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_profile_revisions
    ADD CONSTRAINT v1_profile_revisions_pkey PRIMARY KEY (profile_revision_id);


--
-- Name: v1_reconciliations v1_reconciliations_device_id_client_state_revision_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_reconciliations
    ADD CONSTRAINT v1_reconciliations_device_id_client_state_revision_key UNIQUE (device_id, client_state_revision);


--
-- Name: v1_reconciliations v1_reconciliations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_reconciliations
    ADD CONSTRAINT v1_reconciliations_pkey PRIMARY KEY (reconcile_id);


--
-- Name: v1_recording_reports v1_recording_reports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_reports
    ADD CONSTRAINT v1_recording_reports_pkey PRIMARY KEY (report_id);


--
-- Name: v1_recording_requests v1_recording_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_requests
    ADD CONSTRAINT v1_recording_requests_pkey PRIMARY KEY (recording_request_id);


--
-- Name: v1_records v1_records_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_pkey PRIMARY KEY (record_id);


--
-- Name: v1_runs v1_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_runs
    ADD CONSTRAINT v1_runs_pkey PRIMARY KEY (run_id);


--
-- Name: v1_segment_summary v1_segment_summary_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_segment_summary
    ADD CONSTRAINT v1_segment_summary_pkey PRIMARY KEY (segment_id, source_kind, sensor_kind);


--
-- Name: v1_segments v1_segments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_segments
    ADD CONSTRAINT v1_segments_pkey PRIMARY KEY (segment_id);


--
-- Name: v1_server_settings v1_server_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_server_settings
    ADD CONSTRAINT v1_server_settings_pkey PRIMARY KEY (key);


--
-- Name: v1_tasks v1_tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_tasks
    ADD CONSTRAINT v1_tasks_pkey PRIMARY KEY (task_id);


--
-- Name: v1_value_buckets v1_value_buckets_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_value_buckets
    ADD CONSTRAINT v1_value_buckets_pkey PRIMARY KEY (segment_id, parameter_id, synthetic, bucket_start);


--
-- Name: v1_values v1_values_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_values
    ADD CONSTRAINT v1_values_pkey PRIMARY KEY (record_id, parameter_id);


--
-- Name: v1_vehicle_access v1_vehicle_access_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_vehicle_access
    ADD CONSTRAINT v1_vehicle_access_pkey PRIMARY KEY (user_id, vehicle_id);


--
-- Name: v1_vehicles v1_vehicles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_vehicles
    ADD CONSTRAINT v1_vehicles_pkey PRIMARY KEY (vehicle_id);


--
-- Name: ix_v1_capabilities_vehicle_recent; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_capabilities_vehicle_recent ON public.v1_capability_snapshots USING btree (vehicle_id, observed_at DESC, snapshot_id);


--
-- Name: ix_v1_command_delivery; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_command_delivery ON public.v1_command_requests USING btree (device_id, status, expires_at, issued_at);


--
-- Name: ix_v1_command_report_command; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_command_report_command ON public.v1_command_reports USING btree (command_id, received_at);


--
-- Name: ix_v1_display_reports_device; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_display_reports_device ON public.v1_display_reports USING btree (device_id, reported_at DESC);


--
-- Name: ix_v1_display_reports_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_display_reports_request ON public.v1_display_reports USING btree (display_request_id, received_at);


--
-- Name: ix_v1_display_requests_vehicle; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_display_requests_vehicle ON public.v1_display_requests USING btree (vehicle_id, issued_at DESC);


--
-- Name: ix_v1_measurement_plans_vehicle; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_measurement_plans_vehicle ON public.v1_measurement_plans USING btree (vehicle_id, created_at DESC);


--
-- Name: ix_v1_recording_reports_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_recording_reports_request ON public.v1_recording_reports USING btree (recording_request_id, received_at);


--
-- Name: ix_v1_recording_requests_vehicle; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_v1_recording_requests_vehicle ON public.v1_recording_requests USING btree (vehicle_id, issued_at DESC);


--
-- Name: uq_v1_display_open_device; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_display_open_device ON public.v1_display_requests USING btree (device_id) WHERE (status = ANY (ARRAY['queued'::text, 'held'::text]));


--
-- Name: uq_v1_logger_definitions_current; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_logger_definitions_current ON public.v1_logger_definitions USING btree (vehicle_id) WHERE (ended_at IS NULL);


--
-- Name: uq_v1_plan_decision_revoked; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_plan_decision_revoked ON public.v1_plan_decisions USING btree (plan_revision_id) WHERE (decision = 'revoked'::text);


--
-- Name: uq_v1_plan_decision_terminal; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_plan_decision_terminal ON public.v1_plan_decisions USING btree (plan_revision_id) WHERE (decision = ANY (ARRAY['approved'::text, 'rejected'::text]));


--
-- Name: uq_v1_recording_open_device; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_recording_open_device ON public.v1_recording_requests USING btree (device_id) WHERE (status = ANY (ARRAY['queued'::text, 'waiting_ecu'::text]));


--
-- Name: uq_v1_task_active_vehicle; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_v1_task_active_vehicle ON public.v1_tasks USING btree (vehicle_id) WHERE (state = 'active'::text);


--
-- Name: v1_admin_audit_at_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_admin_audit_at_idx ON public.v1_admin_audit USING btree (at);


--
-- Name: v1_enrollment_codes_vehicle_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_enrollment_codes_vehicle_idx ON public.v1_enrollment_codes USING btree (vehicle_id, created_at);


--
-- Name: v1_mcp_grant_audit_subject_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_mcp_grant_audit_subject_idx ON public.v1_mcp_grant_audit USING btree (subject, at);


--
-- Name: v1_observation_run_seq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX v1_observation_run_seq ON public.v1_records USING btree (run_id, sequence) WHERE (kind = 'observation'::text);


--
-- Name: v1_records_marker_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_records_marker_time ON public.v1_records USING btree (vehicle_id, captured_at, record_id) WHERE (kind = ANY (ARRAY['gap'::text, 'event'::text]));


--
-- Name: v1_records_run_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_records_run_time ON public.v1_records USING btree (run_id, captured_at) INCLUDE (record_id, segment_id, profile_revision_id, vehicle_id, source_kind, received_at) WHERE (kind = 'observation'::text);


--
-- Name: v1_records_vehicle_ingest_seq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX v1_records_vehicle_ingest_seq ON public.v1_records USING btree (vehicle_id, ingest_seq);


--
-- Name: v1_records_vehicle_sensor_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_records_vehicle_sensor_time ON public.v1_records USING btree (vehicle_id, sensor_kind, captured_at, record_id) WHERE (kind = 'observation'::text);


--
-- Name: v1_records_vehicle_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_records_vehicle_time ON public.v1_records USING btree (vehicle_id, captured_at, record_id);


--
-- Name: v1_segment_summary_run; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_segment_summary_run ON public.v1_segment_summary USING btree (run_id);


--
-- Name: v1_value_buckets_vehicle_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_value_buckets_vehicle_time ON public.v1_value_buckets USING btree (vehicle_id, bucket_start);


--
-- Name: v1_values_filter; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_values_filter ON public.v1_values USING btree (parameter_id, value, record_id);


--
-- Name: v1_vehicle_access_vehicle; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX v1_vehicle_access_vehicle ON public.v1_vehicle_access USING btree (vehicle_id);


--
-- Name: v1_admin_audit v1_admin_audit_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_admin_audit_immutable BEFORE DELETE OR UPDATE ON public.v1_admin_audit FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_command_resolutions v1_command_resolutions_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_command_resolutions_immutable BEFORE DELETE OR UPDATE ON public.v1_command_resolutions FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_display_reports v1_display_reports_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_display_reports_immutable BEFORE DELETE OR UPDATE ON public.v1_display_reports FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_display_requests v1_display_requests_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_display_requests_immutable BEFORE DELETE OR UPDATE ON public.v1_display_requests FOR EACH ROW EXECUTE FUNCTION public.v1_display_request_immutable();


--
-- Name: v1_logger_definitions v1_logger_definitions_end_only; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_logger_definitions_end_only BEFORE DELETE OR UPDATE ON public.v1_logger_definitions FOR EACH ROW EXECUTE FUNCTION public.v1_logger_definition_end_only();


--
-- Name: v1_measurement_plans v1_measurement_plans_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_measurement_plans_immutable BEFORE DELETE OR UPDATE ON public.v1_measurement_plans FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_plan_decisions v1_plan_decisions_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_plan_decisions_immutable BEFORE DELETE OR UPDATE ON public.v1_plan_decisions FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_plan_revisions v1_plan_revisions_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_plan_revisions_immutable BEFORE DELETE OR UPDATE ON public.v1_plan_revisions FOR EACH ROW EXECUTE FUNCTION public.v1_plan_revision_immutable();


--
-- Name: v1_recording_reports v1_recording_reports_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_recording_reports_immutable BEFORE DELETE OR UPDATE ON public.v1_recording_reports FOR EACH ROW EXECUTE FUNCTION public.v1_mp_reject_mutation();


--
-- Name: v1_recording_requests v1_recording_requests_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER v1_recording_requests_immutable BEFORE DELETE OR UPDATE ON public.v1_recording_requests FOR EACH ROW EXECUTE FUNCTION public.v1_recording_request_immutable();


--
-- Name: v1_approval_scopes v1_approval_scopes_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_approval_scopes
    ADD CONSTRAINT v1_approval_scopes_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.v1_tasks(task_id);


--
-- Name: v1_approval_scopes v1_approval_scopes_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_approval_scopes
    ADD CONSTRAINT v1_approval_scopes_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_capability_parameters v1_capability_parameters_snapshot_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_capability_parameters
    ADD CONSTRAINT v1_capability_parameters_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES public.v1_capability_snapshots(snapshot_id);


--
-- Name: v1_capability_snapshots v1_capability_snapshots_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_capability_snapshots
    ADD CONSTRAINT v1_capability_snapshots_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_capability_snapshots v1_capability_snapshots_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_capability_snapshots
    ADD CONSTRAINT v1_capability_snapshots_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_command_reports v1_command_reports_command_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_reports
    ADD CONSTRAINT v1_command_reports_command_id_fkey FOREIGN KEY (command_id) REFERENCES public.v1_command_requests(command_id);


--
-- Name: v1_command_reports v1_command_reports_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_reports
    ADD CONSTRAINT v1_command_reports_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_command_requests v1_command_requests_approval_scope_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_approval_scope_id_fkey FOREIGN KEY (approval_scope_id) REFERENCES public.v1_approval_scopes(approval_scope_id);


--
-- Name: v1_command_requests v1_command_requests_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_command_requests v1_command_requests_expected_profile_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_expected_profile_revision_id_fkey FOREIGN KEY (expected_profile_revision_id) REFERENCES public.v1_profile_revisions(profile_revision_id);


--
-- Name: v1_command_requests v1_command_requests_plan_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_plan_revision_id_fkey FOREIGN KEY (plan_revision_id) REFERENCES public.v1_plan_revisions(plan_revision_id);


--
-- Name: v1_command_requests v1_command_requests_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.v1_tasks(task_id);


--
-- Name: v1_command_requests v1_command_requests_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_requests
    ADD CONSTRAINT v1_command_requests_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_command_resolutions v1_command_resolutions_command_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_resolutions
    ADD CONSTRAINT v1_command_resolutions_command_id_fkey FOREIGN KEY (command_id) REFERENCES public.v1_command_requests(command_id);


--
-- Name: v1_command_resolutions v1_command_resolutions_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_resolutions
    ADD CONSTRAINT v1_command_resolutions_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_command_resolutions v1_command_resolutions_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_command_resolutions
    ADD CONSTRAINT v1_command_resolutions_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_device_status v1_device_status_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_device_status
    ADD CONSTRAINT v1_device_status_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_device_status v1_device_status_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_device_status
    ADD CONSTRAINT v1_device_status_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_devices v1_devices_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_devices
    ADD CONSTRAINT v1_devices_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_display_reports v1_display_reports_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_reports
    ADD CONSTRAINT v1_display_reports_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_display_reports v1_display_reports_display_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_reports
    ADD CONSTRAINT v1_display_reports_display_request_id_fkey FOREIGN KEY (display_request_id) REFERENCES public.v1_display_requests(display_request_id);


--
-- Name: v1_display_requests v1_display_requests_after_plan_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_requests
    ADD CONSTRAINT v1_display_requests_after_plan_revision_id_fkey FOREIGN KEY (after_plan_revision_id) REFERENCES public.v1_plan_revisions(plan_revision_id);


--
-- Name: v1_display_requests v1_display_requests_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_requests
    ADD CONSTRAINT v1_display_requests_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_display_requests v1_display_requests_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_display_requests
    ADD CONSTRAINT v1_display_requests_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_enrollment_codes v1_enrollment_codes_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_codes
    ADD CONSTRAINT v1_enrollment_codes_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_enrollment_codes v1_enrollment_codes_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_enrollment_codes
    ADD CONSTRAINT v1_enrollment_codes_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_ingest_clock v1_ingest_clock_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_ingest_clock
    ADD CONSTRAINT v1_ingest_clock_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_latest_values v1_latest_values_record_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_latest_values
    ADD CONSTRAINT v1_latest_values_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.v1_records(record_id);


--
-- Name: v1_latest_values v1_latest_values_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_latest_values
    ADD CONSTRAINT v1_latest_values_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_logger_definitions v1_logger_definitions_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_logger_definitions
    ADD CONSTRAINT v1_logger_definitions_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_mcp_role_grants v1_mcp_role_grants_subject_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_role_grants
    ADD CONSTRAINT v1_mcp_role_grants_subject_fkey FOREIGN KEY (subject) REFERENCES public.v1_mcp_subjects(subject) ON DELETE CASCADE;


--
-- Name: v1_mcp_vehicle_grants v1_mcp_vehicle_grants_subject_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_vehicle_grants
    ADD CONSTRAINT v1_mcp_vehicle_grants_subject_fkey FOREIGN KEY (subject) REFERENCES public.v1_mcp_subjects(subject) ON DELETE CASCADE;


--
-- Name: v1_mcp_vehicle_grants v1_mcp_vehicle_grants_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_mcp_vehicle_grants
    ADD CONSTRAINT v1_mcp_vehicle_grants_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id) ON DELETE CASCADE;


--
-- Name: v1_measurement_plans v1_measurement_plans_base_plan_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_base_plan_revision_id_fkey FOREIGN KEY (base_plan_revision_id) REFERENCES public.v1_plan_revisions(plan_revision_id);


--
-- Name: v1_measurement_plans v1_measurement_plans_capability_snapshot_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_capability_snapshot_id_fkey FOREIGN KEY (capability_snapshot_id) REFERENCES public.v1_capability_snapshots(snapshot_id);


--
-- Name: v1_measurement_plans v1_measurement_plans_plan_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_plan_revision_id_fkey FOREIGN KEY (plan_revision_id) REFERENCES public.v1_plan_revisions(plan_revision_id);


--
-- Name: v1_measurement_plans v1_measurement_plans_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.v1_tasks(task_id);


--
-- Name: v1_measurement_plans v1_measurement_plans_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_measurement_plans
    ADD CONSTRAINT v1_measurement_plans_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_plan_decisions v1_plan_decisions_approval_scope_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_decisions
    ADD CONSTRAINT v1_plan_decisions_approval_scope_id_fkey FOREIGN KEY (approval_scope_id) REFERENCES public.v1_approval_scopes(approval_scope_id);


--
-- Name: v1_plan_decisions v1_plan_decisions_plan_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_decisions
    ADD CONSTRAINT v1_plan_decisions_plan_revision_id_fkey FOREIGN KEY (plan_revision_id) REFERENCES public.v1_measurement_plans(plan_revision_id);


--
-- Name: v1_plan_revisions v1_plan_revisions_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_plan_revisions
    ADD CONSTRAINT v1_plan_revisions_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.v1_tasks(task_id);


--
-- Name: v1_profile_revisions v1_profile_revisions_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_profile_revisions
    ADD CONSTRAINT v1_profile_revisions_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_profile_revisions v1_profile_revisions_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_profile_revisions
    ADD CONSTRAINT v1_profile_revisions_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_reconciliations v1_reconciliations_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_reconciliations
    ADD CONSTRAINT v1_reconciliations_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_reconciliations v1_reconciliations_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_reconciliations
    ADD CONSTRAINT v1_reconciliations_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_recording_reports v1_recording_reports_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_reports
    ADD CONSTRAINT v1_recording_reports_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_recording_reports v1_recording_reports_recording_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_reports
    ADD CONSTRAINT v1_recording_reports_recording_request_id_fkey FOREIGN KEY (recording_request_id) REFERENCES public.v1_recording_requests(recording_request_id);


--
-- Name: v1_recording_requests v1_recording_requests_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_requests
    ADD CONSTRAINT v1_recording_requests_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_recording_requests v1_recording_requests_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_recording_requests
    ADD CONSTRAINT v1_recording_requests_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_records v1_records_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_records v1_records_profile_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_profile_revision_id_fkey FOREIGN KEY (profile_revision_id) REFERENCES public.v1_profile_revisions(profile_revision_id);


--
-- Name: v1_records v1_records_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.v1_runs(run_id);


--
-- Name: v1_records v1_records_segment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.v1_segments(segment_id);


--
-- Name: v1_records v1_records_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_records
    ADD CONSTRAINT v1_records_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_runs v1_runs_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_runs
    ADD CONSTRAINT v1_runs_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.v1_devices(device_id);


--
-- Name: v1_runs v1_runs_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_runs
    ADD CONSTRAINT v1_runs_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_segment_summary v1_segment_summary_segment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_segment_summary
    ADD CONSTRAINT v1_segment_summary_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.v1_segments(segment_id);


--
-- Name: v1_segments v1_segments_profile_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_segments
    ADD CONSTRAINT v1_segments_profile_revision_id_fkey FOREIGN KEY (profile_revision_id) REFERENCES public.v1_profile_revisions(profile_revision_id);


--
-- Name: v1_segments v1_segments_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_segments
    ADD CONSTRAINT v1_segments_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.v1_runs(run_id);


--
-- Name: v1_tasks v1_tasks_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_tasks
    ADD CONSTRAINT v1_tasks_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id);


--
-- Name: v1_value_buckets v1_value_buckets_segment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_value_buckets
    ADD CONSTRAINT v1_value_buckets_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.v1_segments(segment_id);


--
-- Name: v1_values v1_values_record_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_values
    ADD CONSTRAINT v1_values_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.v1_records(record_id);


--
-- Name: v1_vehicle_access v1_vehicle_access_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.v1_vehicle_access
    ADD CONSTRAINT v1_vehicle_access_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.v1_vehicles(vehicle_id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--


-- Data row normally written by alembic (not part of pg_dump --schema-only).
INSERT INTO public.v1_alembic_version (version_num) VALUES ('0022_run_time_index');
