// Types of the management API for measurement plans (docs/interfaces/admin_api_v1_plans.md,
// W4-A v0.1). They mirror the JSON exactly; keep both in sync when either side changes.

export type PlanState = 'draft' | 'approved' | 'rejected' | 'revoked' | 'expired' | 'superseded'
export type ApprovalState = 'pending' | 'approved' | 'rejected' | 'revoked' | 'expired'
export type PlanAction = 'approve' | 'reject' | 'issue' | 'revoke'
/** list filter: a state, or 'pending' (= current draft awaiting approval) */
export type PlanStateFilter = PlanState | 'pending'
export type SensorKind = 'ecu' | 'gnss' | 'imu'

/** creator / decider: never the full identity, only its origin and a short hash */
/** automatic: accepted by technical validation on this requester's behalf (M3.1), nobody reviewed it */
export interface Actor { origin: 'mcp' | 'web_admin' | 'cli' | 'other'; hint: string; automatic?: true }

export interface PlannableParameter {
  parameter_id: string; name: string | null; unit: string | null; sensor_kind: SensorKind
  /** verified_readable / possibly_supported / unsupported / defined … */
  availability: string
  /** true only for verified_readable; false must never be shown as "supported" */
  verified: boolean
  max_rate_hz: number
}
export interface PlanLimits {
  max_parameters: number; max_rate_hz: number; max_total_parameters: number
  per_sensor: Record<SensorKind, { max_parameters: number; max_rate_hz: number }>
}
export interface PlannableResponse {
  parameters: PlannableParameter[]; limits: PlanLimits; capability_snapshot_id: string | null
}

export interface PlanListItem {
  plan_revision_id: string; task_id: string; vehicle_id: string; vehicle_display_name: string
  revision_number: number; state: PlanState; approval_state: ApprovalState; purpose: string
  parameter_count: number; validation_ok: boolean; content_hash: string
  base_plan_revision_id: string | null; created_by: Actor | null; created_at: string
  draft_expires_at: string; approval_expires_at: string | null; available_actions: PlanAction[]
}
export interface PlanListResponse { plans: PlanListItem[]; truncated: boolean }

export interface PlanParameter {
  parameter_id: string; name?: string | null; unit?: string | null; sensor_kind?: string | null
  rate_hz: number | null; availability?: string; verified?: boolean
}
export interface ValidationProblem {
  severity: 'error' | 'warning'; code: string
  parameter_id?: string; availability?: string; max_rate_hz?: number
  sensor_kind?: string | null; count?: number; max_parameters?: number
  requested_rate_hz?: number; min_rate_hz?: number; rates_hz?: number[]
}
export interface Validation { ok: boolean; problems: ValidationProblem[] }

export type DeliveryStage = 'pending' | 'leased' | 'delivered' | 'not_delivered'
export interface CommandStages {
  accepted: 'approved' | 'pending'
  delivery: DeliveryStage | string
  /** device report: not_started / received / applying / applied_unverified / verified / failed … */
  application: string
  /** Server-side observation check: not_applicable / awaiting_observations / observed / unverifiable */
  quality: { state: string; reason?: string; synthetic?: boolean; [k: string]: unknown }
}
export interface PlanCommand {
  command_id: string; device_id: string; status: string; updated_at: string; expires_at: string
  stages: CommandStages
  /** the device's own words for failed / rejected */
  result_reason?: string
}
export interface Decision {
  decision: 'approved' | 'rejected' | 'revoked'; decided_at: string; decided_by: Actor | null
  reason: string | null; approval_expires_at: string | null
}
export interface PlanDetail {
  plan_revision_id: string; task_id: string; vehicle_id: string; vehicle_display_name: string
  revision_number: number; state: PlanState; purpose: string
  content_hash: string
  /** first 12 hex of content_hash: shown to the user, never auto-filled */
  confirm_hash: string
  validation: Validation; draft_expires_at: string
  approval: { state: ApprovalState; approval_scope_id: string | null; expires_at: string | null; basis?: 'direct_request' | 'manual' | null }
  /** result of the newest delivery, e.g. waiting_for_recording */
  outcome?: string | null
  parameters: PlanParameter[]; commands: PlanCommand[]
  created_by: Actor | null; created_at: string; capability_snapshot_id: string | null
  base: { plan_revision_id: string; parameters: PlanParameter[] | null } | null
  task_revisions: { plan_revision_id: string; revision_number: number; created_at: string }[]
  history: Decision[]
  available_actions: PlanAction[]
  delivery: {
    simulated_devices: { device_id: string; plan_delivery_mode: 'simulated' }[]
    command_claim_enabled: boolean; simulated_delivery_enabled: boolean
  }
}

export interface DraftRequest {
  vehicle_id: string; purpose: string
  parameters: { parameter_id: string; rate_hz: number | null }[]
  base_plan_revision_id: string | null; expires_in_seconds: number
}
/** M3.1: validate and queue in one request (POST plans/apply) */
export interface ApplyRequest {
  vehicle_id: string; purpose: string; parameters: { parameter_id: string; rate_hz: number | null }[]
  device_id: string | null
}
export type ApplyResponse = {
  accepted: true; state: 'queued' | 'already_requested'; plan_revision_id: string; expires_at: string; audit_recorded: boolean
} | {
  accepted: false; reason: string; message: string; problems?: ValidationProblem[]; device_ids?: string[]; audit_recorded: boolean
}
export interface DraftResponse {
  plan_revision_id: string; state: 'draft'; content_hash: string; validation: Validation
  audit_recorded: boolean; [k: string]: unknown
}
export interface ApproveRequest {
  confirm_hash: string; approval_seconds: number; accept_unverified: boolean; reason: string | null
}
export interface ApproveResponse {
  state: 'approved'; approval_scope_id: string; expires_at: string
  accepted_unverified_parameter_ids: string[]; previous_plan_revision_id: string | null
  audit_recorded: boolean
}
export interface DecisionResponse { state: PlanState; audit_recorded: boolean; cancelled_command_ids?: string[] }
export interface IssueRequest { device_id: string; expires_in_seconds: number; expected_profile_revision_id: string | null }
export interface IssueResponse { status: 'queued'; command_id?: string; expires_at: string; audit_recorded: boolean; [k: string]: unknown }
