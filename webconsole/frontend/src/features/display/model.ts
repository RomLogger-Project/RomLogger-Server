// Types and labels of the display delivery API (docs/interfaces/display_delivery_v1.md §8).
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import type { Actor } from '@/features/plans/types'

export interface DisplayWidget { parameterId: string; label: string; unit: string; style: string }
export interface DisplayPreset { presetId: string; version: number; name: string; widgets: DisplayWidget[] }
export interface DisplayOptions {
  presets: { preset_id: string; name: string; parameter_ids: string[] }[]
  items: { parameter_id: string; name: string; unit: string; availability: string; range_required: boolean }[]
  limits: { max_widgets: number; max_name: number }
}
export interface DisplayRequestView {
  display_request_id: string; device_id: string; outcome: string; reason: string | null
  source: 'built_in' | 'custom'; preset: DisplayPreset; after_plan_revision_id: string | null
  requested_by: Actor | null; issued_at: string; expires_at: string; updated_at: string; can_cancel: boolean
}
export interface DisplayProblem { code: string; parameter_id?: string; [k: string]: unknown }
export type DisplayResponse =
  | { accepted: true; state: 'queued' | 'already_requested'; display_request_id: string; audit_recorded: boolean }
  | { accepted: false; reason: string; message: string; problems?: DisplayProblem[]; device_ids?: string[]; audit_recorded: boolean }
export interface DisplayBody {
  vehicle_id: string; preset_id?: string; name?: string; widgets?: { parameterId: string }[]
  after_plan_revision_id: string | null; device_id: string | null; expires_in_seconds?: number
}

type Tone = 'success' | 'warning' | 'error' | 'info' | 'grey'
const OUTCOME: Record<string, { text: string; tone: Tone }> = {
  waiting_for_measurement: { text: tx('display.waitingForTheMeasurementChange'), tone: 'info' },
  waiting_for_device: { text: tx('display.waitingForTheDevice'), tone: 'info' },
  fetched_by_device: { text: tx('display.receivedByTheDevice'), tone: 'info' },
  held: { text: tx('display.onHoldUntilParked'), tone: 'warning' },
  applied: { text: tx('common.applied'), tone: 'success' },
  rejected: { text: tx('common.rejectedByTheDevice'), tone: 'error' },
  failed: { text: tx('common.failedOnTheDevice'), tone: 'error' },
  expired: { text: tx('common.expired'), tone: 'grey' },
  superseded: { text: tx('display.replacedByANewerChange'), tone: 'grey' },
  cancelled: { text: tx('common.canceled'), tone: 'grey' },
}
export const outcomeLabel = (o: string) => OUTCOME[o] ?? { text: o, tone: 'grey' as Tone }

const REASON: Record<string, string> = {
  vehicle_moving: tx('display.waitingForTheVehicleTo'),
  stop_state_unknown: tx('display.waitingBecauseItCannotBe'),
  already_active: tx('display.theDisplayWasAlreadyThe'),
  measurement_not_applied: tx('display.theDisplayWasNotChanged'),
  measurement_replaced: tx('display.theLinkedMeasurementPlanWas'),
  linked_plan_not_applied: tx('display.theLinkedMeasurementPlanIs'),
  remote_changes_not_permitted: tx('display.remoteChangesAreNotAllowed'),
  'local_safety_gate:remote_changes_paused_by_user': tx('display.remoteChangesAreSuspendedOn'),
  'local_safety_gate:logging_stopped_by_user': tx('display.notChangedBecauseTheDevice'),
  'local_safety_gate:ai_changes_suspended': tx('display.changesAreBlockedByA'),
}
/** Known reasons in Japanese; an unknown one is shown as the device sent it. */
export function reasonText(r: DisplayRequestView): string {
  if (!r.reason || ['expired', 'replaced_by_newer_request', 'cancelled_by_requester'].includes(r.reason)) return ''
  return REASON[r.reason] ?? r.reason
}

const REFUSAL: Record<string, string> = {
  validation_failed: tx('display.thisCannotBeDisplayed'),
  delivery_disabled: tx('common.remoteChangesAreDisabledOn'),
  no_permitted_device: tx('display.thisVehicleHasNoDevice'),
  device_not_permitted: tx('common.theSelectedDeviceDoesNot'),
  device_ambiguous: tx('common.selectADevice'),
  safety_command_pending: tx('common.aStopRequestIsStill'),
  linked_plan_not_available: tx('display.theSelectedMeasurementPlanIs'),
}
export function refusalText(r: Extract<DisplayResponse, { accepted: false }>): string {
  const list = (r.problems ?? []).map((p) => (p.parameter_id ? `${p.parameter_id}: ` : '') + p.code).join(tx('common.separator'))
  return tx('display.notChanged', { reason: REFUSAL[r.reason] ?? serverMessage(r.reason, r.message), detail: list ? tx('display.joinNames', { names: list }) : '' })
}

/** null: the Server decides (1 hour, or as long as the linked measurement change may wait). */
export const EXPIRY_OPTIONS: { value: number | null; title: string }[] = [
  { value: null, title: tx('display.automatic1HourOrThe') },
  { value: 900, title: tx('common.n15Min') }, { value: 3600, title: tx('common.n1Hour') }, { value: 6 * 3600, title: tx('common.n6Hours') }, { value: 86400, title: tx('common.n24Hours') },
]

export interface DisplayForm { choice: string; items: string[]; name: string; after: string | null; device: string | null; expires: number | null }
export const CUSTOM = 'custom'
/** Request body, or null while the form is incomplete. */
export function buildBody(vehicleId: string | null, f: DisplayForm): DisplayBody | null {
  if (!vehicleId) return null
  const common = { vehicle_id: vehicleId, after_plan_revision_id: f.after, device_id: f.device, ...(f.expires === null ? {} : { expires_in_seconds: f.expires }) }
  if (f.choice !== CUSTOM) return { ...common, preset_id: f.choice }
  const name = f.name.trim()
  return name && f.items.length ? { ...common, name, widgets: f.items.map((parameterId) => ({ parameterId })) } : null
}
