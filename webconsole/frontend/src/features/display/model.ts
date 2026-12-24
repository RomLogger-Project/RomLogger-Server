// Types and labels of the display delivery API (docs/interfaces/display_delivery_v1.md §8).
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
  waiting_for_measurement: { text: '計測変更の成功待ち', tone: 'info' },
  waiting_for_device: { text: '端末の取得待ち', tone: 'info' },
  fetched_by_device: { text: '端末が取得済み（結果待ち）', tone: 'info' },
  held: { text: '保留（停車待ち）', tone: 'warning' },
  applied: { text: '端末が反映を報告', tone: 'success' },
  rejected: { text: '端末が拒否', tone: 'error' },
  failed: { text: '端末で失敗', tone: 'error' },
  expired: { text: '期限切れ', tone: 'grey' },
  superseded: { text: '新しい要求に置き換え', tone: 'grey' },
  cancelled: { text: '取消', tone: 'grey' },
}
export const outcomeLabel = (o: string) => OUTCOME[o] ?? { text: o, tone: 'grey' as Tone }

const REASON: Record<string, string> = {
  vehicle_moving: '走行中のため、停車を待っています（古い版のアプリの動作）',
  stop_state_unknown: '停車を確認できないため、待っています（古い版のアプリの動作）',
  already_active: 'すでに同じ表示でした',
  measurement_not_applied: '連動する計測変更が成功しなかったため、表示も変えていません',
  measurement_replaced: '連動する計測計画が別の計画に置き換わりました',
  linked_plan_not_applied: '連動する計測計画が端末で有効ではありません',
  remote_changes_not_permitted: '端末側で遠隔変更が許可されていません',
  'local_safety_gate:remote_changes_paused_by_user': '端末側で遠隔変更が停止されています',
  'local_safety_gate:logging_stopped_by_user': '端末で記録を止めているため、変えていません（古い版のアプリの動作）',
  'local_safety_gate:ai_changes_suspended': '停止指示により変更が止められています',
}
/** Known reasons in Japanese; an unknown one is shown as the device sent it. */
export function reasonText(r: DisplayRequestView): string {
  if (!r.reason || ['expired', 'replaced_by_newer_request', 'cancelled_by_requester'].includes(r.reason)) return ''
  return REASON[r.reason] ?? r.reason
}

const REFUSAL: Record<string, string> = {
  validation_failed: 'この内容では表示できません',
  delivery_disabled: 'Server の配送機能が無効です',
  no_permitted_device: 'この車両に、遠隔変更の配送を許可した端末がありません',
  device_not_permitted: '選んだ端末には配送が許可されていません',
  device_ambiguous: '配送を許可した端末が複数あります。端末を選んでください',
  safety_command_pending: '未完了の停止指示があります',
  linked_plan_not_available: '選んだ計測計画は、この端末で有効ではありません',
}
export function refusalText(r: Extract<DisplayResponse, { accepted: false }>): string {
  const list = (r.problems ?? []).map((p) => (p.parameter_id ? `${p.parameter_id}: ` : '') + p.code).join('、')
  return `変更していません。${REFUSAL[r.reason] ?? r.message}${list ? `（${list}）` : ''}`
}

/** null: the Server decides (1 hour, or as long as the linked measurement change may wait). */
export const EXPIRY_OPTIONS: { value: number | null; title: string }[] = [
  { value: null, title: '自動（1時間。計測変更に連動するときは、その期限まで）' },
  { value: 900, title: '15分' }, { value: 3600, title: '1時間' }, { value: 6 * 3600, title: '6時間' }, { value: 86400, title: '24時間' },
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
