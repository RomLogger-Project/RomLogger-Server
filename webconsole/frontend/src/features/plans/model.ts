// Pure helpers for the plans screens (no Vue, no I/O): labels, the confirm-hash check,
// before/after comparison, draft building and the lifecycle view. Unit-tested in model.test.ts.
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import type {
  Actor, ApplyResponse, ApprovalState, DraftRequest, PlanAction, PlanCommand, PlanDetail, PlannableParameter,
  PlanLimits, PlanParameter, PlanState, PlanStateFilter, ValidationProblem,
} from './types'

type Tone = 'success' | 'warning' | 'error' | 'info' | 'grey'

export const STATE_LABEL: Record<PlanState, { text: string; tone: Tone; help: string }> = {
  draft: { text: tx('plans.draft2'), tone: 'info', help: tx('plans.notSentToTheDevice') },
  approved: { text: tx('common.active'), tone: 'success', help: tx('plans.readyToSendToThe') },
  rejected: { text: tx('plans.reject'), tone: 'grey', help: tx('plans.rejected2') },
  revoked: { text: tx('plans.approvalRevoked'), tone: 'grey', help: tx('plans.sendingWasWithdrawn') },
  expired: { text: tx('common.expired'), tone: 'warning', help: tx('plans.expiredSettingsAlreadyAppliedOn') },
  superseded: { text: tx('plans.replaced'), tone: 'grey', help: tx('plans.replacedByANewerPlan') },
}
export const APPROVAL_LABEL: Record<ApprovalState, string> = {
  pending: tx('plans.undecided'), approved: tx('plans.approval'), rejected: tx('plans.reject'), revoked: tx('common.canceled'), expired: tx('common.expired'),
}
export const FILTERS: { value: PlanStateFilter | null; text: string }[] = [
  { value: null, text: tx('common.all') }, { value: 'approved', text: tx('common.active') },
  { value: 'pending', text: tx('plans.draft2') }, { value: 'rejected', text: tx('plans.reject') }, { value: 'revoked', text: tx('common.canceled') },
  { value: 'expired', text: tx('common.expired') }, { value: 'superseded', text: tx('plans.replaced') },
]
export const ACTION_LABEL: Record<PlanAction, string> = {
  approve: tx('plans.approval'), reject: tx('plans.reject'), revoke: tx('plans.approvalRevoked'), issue: tx('plans.sendToDevice3'),
}
export const ORIGIN_LABEL: Record<Actor['origin'], string> = {
  mcp: tx('plans.aiMcp'), web_admin: tx('plans.webConsole'), cli: tx('plans.serverCommand'), other: tx('plans.other'),
}
export function actorText(a: Actor | null | undefined): string {
  if (!a) return '—'
  const who = tx('common.joinNameId', { name: ORIGIN_LABEL[a.origin] ?? a.origin, id: a.hint })
  return a.automatic ? tx('plans.acceptedAutomatically2', { who }) : who
}

export const AVAILABILITY_LABEL: Record<string, { text: string; tone: Tone }> = {
  verified_readable: { text: tx('plans.verifiedReadable'), tone: 'success' },
  possibly_supported: { text: tx('common.notVerified'), tone: 'warning' },
  defined: { text: tx('common.notVerified'), tone: 'warning' },
  unsupported: { text: tx('plans.notSupported'), tone: 'error' },
}
export function availabilityLabel(a: string | undefined, verified?: boolean): { text: string; tone: Tone } {
  if (a && AVAILABILITY_LABEL[a]) {
    // never label something "confirmed" unless the server says verified
    if (a === 'verified_readable' && verified === false) return { text: tx('common.notVerified'), tone: 'warning' }
    return AVAILABILITY_LABEL[a]
  }
  return { text: a ? tx('common.notVerified') : tx('common.unknown'), tone: 'warning' }
}

export function problemText(p: ValidationProblem): string {
  const pid = p.parameter_id ? `${p.parameter_id}: ` : ''
  switch (p.code) {
    case 'UNKNOWN_PARAMETER': return tx('plans.notDefinedAsAParameter', { prefix: pid })
    case 'UNSUPPORTED_PARAMETER': return tx('plans.notSupportedByThisVehicle', { prefix: pid })
    case 'UNVERIFIED_CAPABILITY': return tx('plans.notVerifiedAsReadable', { prefix: pid })
    case 'RATE_TOO_HIGH': return tx('plans.theRateIsOverThe', { prefix: pid, hz: p.max_rate_hz })
    case 'TOO_MANY_PARAMETERS': return tx('plans.parametersIsOverTheLimit', { prefix: p.sensor_kind ? p.sensor_kind.toUpperCase() + tx('plans.separator') : tx('plans.total'), count: p.count, max: p.max_parameters })
    case 'MIXED_RATES': return tx('plans.hasMixedRatesHzUse', { kind: (p.sensor_kind ?? '').toUpperCase(), rates: (p.rates_hz ?? []).join(tx('common.separator')) })
    case 'RATE_TOO_LOW': return tx('plans.theRateIsTooLow', { kind: (p.sensor_kind ?? '').toUpperCase(), hz: p.min_rate_hz })
    case 'KLINE_CAPACITY': return tx('plans.readingEcuParametersAtHz', { count: p.count, hz: p.requested_rate_hz, max: p.max_rate_hz })
    default: return `${pid}${p.code}`
  }
}
const REFUSAL_TEXT: Record<string, string> = {
  validation_failed: tx('plans.theseParametersAndRatesCannot'),
  delivery_disabled: tx('common.remoteChangesAreDisabledOn'),
  no_permitted_device: tx('plans.thisVehicleHasNoDevice2'),
  device_not_permitted: tx('common.theSelectedDeviceDoesNot'),
  device_ambiguous: tx('common.selectADevice'),
  safety_command_pending: tx('common.aStopRequestIsStill'),
  change_in_progress: tx('plans.thePreviousChangeIsBeing'),
  device_state_unresolved: tx('plans.theResultOfThePrevious'),
}
export function refusalText(r: Extract<ApplyResponse, { accepted: false }>): string {
  return tx('plans.notChanged', { reason: REFUSAL_TEXT[r.reason] ?? serverMessage(r.reason, r.message) })
}
export const hasUnverified = (problems: ValidationProblem[]) => problems.some((p) => p.code === 'UNVERIFIED_CAPABILITY')

// ---- confirm hash (typed by the user; never auto-filled) ----
export const MIN_CONFIRM = 12
export function normalizeConfirm(input: string): string { return input.replace(/\s+/g, '').toLowerCase() }
/** 'short' | 'not_hex' | 'mismatch' | 'ok' — the server re-checks; this only explains the button state. */
export function checkConfirm(input: string, contentHash: string): 'empty' | 'short' | 'not_hex' | 'mismatch' | 'ok' {
  const v = normalizeConfirm(input)
  if (!v) return 'empty'
  if (!/^[0-9a-f]+$/.test(v)) return 'not_hex'
  if (v.length < MIN_CONFIRM) return 'short'
  return contentHash.toLowerCase().startsWith(v) ? 'ok' : 'mismatch'
}
export const CONFIRM_HINT: Record<ReturnType<typeof checkConfirm>, string> = {
  empty: tx('plans.enterTheFirst12Digits3'),
  short: tx('plans.enterAtLeastDigits', { min: MIN_CONFIRM }),
  not_hex: tx('plans.useOnly09And'),
  mismatch: tx('plans.doesNotMatchTheFingerprint'),
  ok: tx('plans.matches'),
}
/** 0123456789ab -> "0123 4567 89ab" (easier to read aloud) */
export function groupHash(h: string): string { return (h.match(/.{1,4}/g) ?? []).join(' ') }

// ---- before / after ----
export type DiffKind = 'added' | 'removed' | 'rate_changed' | 'same'
export interface DiffRow { parameter_id: string; name: string | null; unit: string | null; before: number | null | undefined; after: number | null | undefined; kind: DiffKind }
export function diffParameters(base: PlanParameter[] | null | undefined, current: PlanParameter[]): DiffRow[] {
  const b = new Map((base ?? []).map((p) => [p.parameter_id, p]))
  const rows: DiffRow[] = []
  for (const p of current) {
    const old = b.get(p.parameter_id)
    rows.push({
      parameter_id: p.parameter_id, name: p.name ?? old?.name ?? null, unit: p.unit ?? old?.unit ?? null,
      before: old ? old.rate_hz : undefined, after: p.rate_hz,
      kind: !base ? 'same' : !old ? 'added' : old.rate_hz === p.rate_hz ? 'same' : 'rate_changed',
    })
    b.delete(p.parameter_id)
  }
  for (const old of b.values()) rows.push({ parameter_id: old.parameter_id, name: old.name ?? null, unit: old.unit ?? null, before: old.rate_hz, after: undefined, kind: 'removed' })
  return rows
}
export const rateText = (r: number | null | undefined) => r === undefined ? '—' : r === null ? tx('plans.default') : `${r} Hz`

// ---- lifecycle: plan → approval → delivery queue → device ACK/apply → observation ----
export type StepState = 'done' | 'current' | 'todo' | 'stopped' | 'na'
export interface Step { key: 'draft' | 'approval' | 'queued' | 'device' | 'observed'; title: string; state: StepState; text: string }

const APPLY_TEXT: Record<string, string> = {
  not_started: tx('plans.noReportFromTheDevice'), received: tx('plans.receivedByTheDevice'), applying: tx('plans.beingAppliedByTheDevice'),
  applied_unverified: tx('plans.appliedByTheDeviceMeasurement'), verified: tx('plans.appliedByTheDevice'), failed: tx('common.failedOnTheDevice'),
  rejected: tx('common.rejectedByTheDevice'), expired: tx('plans.expiredNoReportFromThe'), cancelled: tx('plans.canceledBeforeSending'), unknown: tx('plans.unknownResultCannotBeConfirmed'),
}
const DELIVERY_TEXT: Record<string, string> = {
  pending: tx('plans.waitingToSend'), leased: tx('plans.beingReceivedByTheDevice'), delivered: tx('plans.sentToTheDevice'), not_delivered: tx('plans.endedWithoutSending'),
}
const QUALITY_TEXT: Record<string, string> = {
  not_applicable: tx('plans.notApplicable'), awaiting_observations: tx('plans.waitingForMeasurement'), observed: tx('plans.measuringAsPlanned'), unverifiable: tx('plans.cannotBeConfirmed'),
}
export const applyText = (s: string) => APPLY_TEXT[s] ?? s
export const deliveryText = (s: string, outcome?: string | null) =>
  s === 'pending' && outcome === 'waiting_for_recording' ? tx('plans.waitingForARecordingSent') : DELIVERY_TEXT[s] ?? s
export const qualityText = (q: PlanCommand['stages']['quality']) => (QUALITY_TEXT[q.state] ?? q.state)

/** Most advanced command (latest issued) drives the summary; every command is listed separately too. */
export function lifecycle(d: Pick<PlanDetail, 'state' | 'approval' | 'commands' | 'history' | 'outcome'>): Step[] {
  const approvedEver = d.history.some((h) => h.decision === 'approved') || d.approval.approval_scope_id !== null
  const stopped = d.state === 'rejected' || d.state === 'revoked' || d.state === 'superseded' || d.state === 'expired'
  const cmd = d.commands[d.commands.length - 1]
  const steps: Step[] = [
    { key: 'draft', title: tx('plans.plan'), state: 'done', text: tx('plans.savedAsDraft') },
    {
      key: 'approval', title: d.approval.basis === 'direct_request' ? tx('plans.accepted') : tx('plans.approval'), text: d.approval.basis === 'direct_request' ? tx('plans.acceptedAutomatically3', { note: d.state === 'revoked' ? tx('plans.thenRevoked') : '' }) : approvedEver ? tx('plans.approved', { note: d.state === 'revoked' ? tx('plans.thenRevoked2') : d.state === 'expired' ? tx('plans.approvalExpired') : d.state === 'superseded' ? tx('plans.replacedByAnotherPlan') : '' }) : d.state === 'rejected' ? tx('plans.reject') : stopped ? tx('plans.notApproved', { state: STATE_LABEL[d.state].text }) : tx('plans.waitingForApproval'),
      state: approvedEver ? (d.state === 'revoked' ? 'stopped' : 'done') : stopped ? 'stopped' : 'current',
    },
    { key: 'queued', title: tx('plans.sending'), state: 'todo', text: tx('plans.notRegistered') },
    { key: 'device', title: tx('plans.applyingOnDevice'), state: 'todo', text: '—' },
    { key: 'observed', title: tx('plans.measurementCheck'), state: 'todo', text: '—' },
  ]
  if (!cmd) {
    if (approvedEver && d.state === 'approved') { steps[2].state = 'current'; steps[2].text = tx('plans.notRegistered') }
    if (stopped) for (const s of steps.slice(2)) s.state = 'na'
    return steps
  }
  const del = String(cmd.stages.delivery)
  steps[2].state = del === 'not_delivered' ? 'stopped' : del === 'pending' ? 'current' : 'done'
  steps[2].text = deliveryText(del, d.outcome)
  const app = cmd.stages.application
  steps[3].text = applyText(app)
  steps[3].state = app === 'not_started' ? (del === 'pending' ? 'todo' : 'current')
    : ['failed', 'rejected', 'expired', 'cancelled', 'unknown'].includes(app) ? 'stopped'
      : ['applied_unverified', 'verified'].includes(app) ? 'done' : 'current'
  const q = cmd.stages.quality
  steps[4].text = qualityText(q)
  steps[4].state = q.state === 'observed' ? 'done' : q.state === 'awaiting_observations' ? 'current' : q.state === 'unverifiable' ? 'stopped' : 'na'
  return steps
}

// ---- draft form ----
export interface Selection { parameter_id: string; rate_hz: number | null }
export interface DraftCheck { ok: boolean; errors: string[]; warnings: string[] }
export const PURPOSE_MAX = 500
export const DRAFT_EXPIRY_OPTIONS = [
  { value: 3600, text: tx('common.n1Hour') }, { value: 6 * 3600, text: tx('common.n6Hours') }, { value: 86400, text: tx('plans.n1Day') }, { value: 7 * 86400, text: tx('plans.n7Days') },
]
export const APPROVAL_OPTIONS = [
  { value: 900, text: tx('common.n15Min') }, { value: 3600, text: tx('common.n1Hour') }, { value: 6 * 3600, text: tx('common.n6Hours') }, { value: 86400, text: tx('common.n24Hours') },
]

/** Client-side pre-check only (the server validates again and stores problems on the draft). */
export function checkDraft(purpose: string, sel: Selection[], catalog: PlannableParameter[], limits: PlanLimits | null): DraftCheck {
  const errors: string[] = []; const warnings: string[] = []
  const p = purpose.trim()
  if (!p) errors.push(tx('plans.enterThePurpose'))
  else if (p.length > PURPOSE_MAX) errors.push(tx('plans.thePurposeCanBeUp', { max: PURPOSE_MAX }))
  if (!sel.length) errors.push(tx('plans.selectAtLeastOneParameter'))
  const byId = new Map(catalog.map((c) => [c.parameter_id, c]))
  const counts: Record<string, number> = {}
  for (const s of sel) {
    const c = byId.get(s.parameter_id)
    if (!c) { errors.push(tx('plans.cannotBeMeasuredOnThis', { id: s.parameter_id })); continue }
    counts[c.sensor_kind] = (counts[c.sensor_kind] ?? 0) + 1
    if (c.availability === 'unsupported') errors.push(tx('plans.notSupported2', { id: s.parameter_id }))
    else if (!c.verified) warnings.push(tx('plans.notVerifiedAsReadable2', { id: s.parameter_id }))
    if (s.rate_hz !== null && !(Number.isFinite(s.rate_hz) && s.rate_hz > 0)) errors.push(tx('plans.enterAPositiveRateOr', { id: s.parameter_id }))
    else if (s.rate_hz !== null && s.rate_hz > c.max_rate_hz) errors.push(tx('plans.theRateIsOverThe2', { id: s.parameter_id, hz: c.max_rate_hz }))
  }
  if (limits) {
    for (const [k, n] of Object.entries(counts)) {
      const cap = limits.per_sensor[k as keyof PlanLimits['per_sensor']]?.max_parameters
      if (cap !== undefined && n > cap) errors.push(tx('plans.parametersIsOverTheLimit2', { kind: k.toUpperCase(), count: n, max: cap }))
    }
    if (sel.length > limits.max_total_parameters) errors.push(tx('plans.parametersIsOverTheTotal', { count: sel.length, max: limits.max_total_parameters }))
  }
  return { ok: errors.length === 0, errors, warnings }
}

export function buildDraft(vehicleId: string, purpose: string, sel: Selection[], expires: number, base: string | null): DraftRequest {
  return {
    vehicle_id: vehicleId, purpose: purpose.trim().replace(/\s+/g, ' '),
    parameters: sel.map((s) => ({ parameter_id: s.parameter_id, rate_hz: s.rate_hz })),
    base_plan_revision_id: base, expires_in_seconds: expires,
  }
}

/** Parse a rate text box: '' -> null (server default), otherwise a number (NaN stays invalid). */
export function parseRate(text: string): number | null {
  const t = text.trim()
  return t === '' ? null : Number(t)
}
