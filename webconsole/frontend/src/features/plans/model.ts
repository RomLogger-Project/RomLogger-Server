// Pure helpers for the plans screens (no Vue, no I/O): labels, the confirm-hash check,
// before/after comparison, draft building and the lifecycle view. Unit-tested in model.test.ts.
import type {
  Actor, ApplyResponse, ApprovalState, DraftRequest, PlanAction, PlanCommand, PlanDetail, PlannableParameter,
  PlanLimits, PlanParameter, PlanState, PlanStateFilter, ValidationProblem,
} from './types'

type Tone = 'success' | 'warning' | 'error' | 'info' | 'grey'

export const STATE_LABEL: Record<PlanState, { text: string; tone: Tone; help: string }> = {
  draft: { text: '下書き', tone: 'info', help: 'まだ端末へ送っていません' },
  approved: { text: '有効', tone: 'success', help: '端末へ送れる計画です' },
  rejected: { text: '却下', tone: 'grey', help: '却下されました' },
  revoked: { text: '承認取消', tone: 'grey', help: '送信が取り消されました' },
  expired: { text: '期限切れ', tone: 'warning', help: '期限が切れました。端末に適用済みの設定はそのままです' },
  superseded: { text: '置き換え済み', tone: 'grey', help: '新しい計画に置き換えられました' },
}
export const APPROVAL_LABEL: Record<ApprovalState, string> = {
  pending: '未判断', approved: '承認', rejected: '却下', revoked: '取消', expired: '期限切れ',
}
export const FILTERS: { value: PlanStateFilter | null; text: string }[] = [
  { value: null, text: 'すべて' }, { value: 'approved', text: '有効' },
  { value: 'pending', text: '下書き' }, { value: 'rejected', text: '却下' }, { value: 'revoked', text: '取消' },
  { value: 'expired', text: '期限切れ' }, { value: 'superseded', text: '置き換え済み' },
]
export const ACTION_LABEL: Record<PlanAction, string> = {
  approve: '承認', reject: '却下', revoke: '承認取消', issue: '端末へ送信',
}
export const ORIGIN_LABEL: Record<Actor['origin'], string> = {
  mcp: 'AI（MCP）', web_admin: 'Web管理画面', cli: 'サーバーのコマンド', other: 'その他',
}
export function actorText(a: Actor | null | undefined): string {
  if (!a) return '—'
  const who = `${ORIGIN_LABEL[a.origin] ?? a.origin}（${a.hint}）`
  return a.automatic ? `${who}（自動で受付）` : who
}

export const AVAILABILITY_LABEL: Record<string, { text: string; tone: Tone }> = {
  verified_readable: { text: '読み取り確認済み', tone: 'success' },
  possibly_supported: { text: '未確認', tone: 'warning' },
  defined: { text: '未確認', tone: 'warning' },
  unsupported: { text: '非対応', tone: 'error' },
}
export function availabilityLabel(a: string | undefined, verified?: boolean): { text: string; tone: Tone } {
  if (a && AVAILABILITY_LABEL[a]) {
    // never label something "confirmed" unless the server says verified
    if (a === 'verified_readable' && verified === false) return { text: '未確認', tone: 'warning' }
    return AVAILABILITY_LABEL[a]
  }
  return { text: a ? '未確認' : '不明', tone: 'warning' }
}

export function problemText(p: ValidationProblem): string {
  const pid = p.parameter_id ? `${p.parameter_id}: ` : ''
  switch (p.code) {
    case 'UNKNOWN_PARAMETER': return `${pid}この車両の計測項目として定義されていません`
    case 'UNSUPPORTED_PARAMETER': return `${pid}この車両では非対応です`
    case 'UNVERIFIED_CAPABILITY': return `${pid}読み取れるか未確認です`
    case 'RATE_TOO_HIGH': return `${pid}周期が上限（${p.max_rate_hz} Hz）を超えています`
    case 'TOO_MANY_PARAMETERS': return `${p.sensor_kind ? p.sensor_kind.toUpperCase() + ' の' : '全体の'}項目数 ${p.count} が上限 ${p.max_parameters} を超えています`
    case 'MIXED_RATES': return `${(p.sensor_kind ?? '').toUpperCase()} の周期が混在しています（${(p.rates_hz ?? []).join('、')} Hz）。1つの周期にそろえてください`
    case 'RATE_TOO_LOW': return `${(p.sensor_kind ?? '').toUpperCase()} の周期が低すぎます。${p.min_rate_hz} Hz 以上にしてください`
    case 'KLINE_CAPACITY': return `ECU ${p.count} 項目を ${p.requested_rate_hz} Hz で読むと K-Line の通信容量を超える見込みです。${p.max_rate_hz} Hz 以下にするか、項目を減らすか、ECU の周期をすべて空欄（端末の最大の速さ）にしてください`
    default: return `${pid}${p.code}`
  }
}
const REFUSAL_TEXT: Record<string, string> = {
  validation_failed: 'この項目・周期では計測できません',
  delivery_disabled: 'サーバーで遠隔変更が無効になっています',
  no_permitted_device: 'この車両に、遠隔変更を許可した端末がありません。許可はサーバーのコマンドで行います',
  device_not_permitted: '選んだ端末は遠隔変更が許可されていません',
  device_ambiguous: '端末を選んでください',
  safety_command_pending: '停止の指示がまだ終わっていません',
  change_in_progress: '前の変更を適用中です。終わってから、もう一度お試しください',
  device_state_unresolved: '前の変更の結果がまだ分かりません。端末の報告を待ってください',
}
export function refusalText(r: Extract<ApplyResponse, { accepted: false }>): string {
  return `変更していません。${REFUSAL_TEXT[r.reason] ?? r.message}`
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
  empty: '表示中の先頭12桁を入力してください',
  short: `${MIN_CONFIRM}桁以上入力してください`,
  not_hex: '0〜9 と a〜f だけを入力してください',
  mismatch: '識別値と一致しません',
  ok: '一致しています',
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
export const rateText = (r: number | null | undefined) => r === undefined ? '—' : r === null ? '既定' : `${r} Hz`

// ---- lifecycle: plan → approval → delivery queue → device ACK/apply → observation ----
export type StepState = 'done' | 'current' | 'todo' | 'stopped' | 'na'
export interface Step { key: 'draft' | 'approval' | 'queued' | 'device' | 'observed'; title: string; state: StepState; text: string }

const APPLY_TEXT: Record<string, string> = {
  not_started: '端末からの報告なし', received: '端末が受信', applying: '端末が適用中',
  applied_unverified: '端末が適用（計測は未確認）', verified: '端末が適用', failed: '端末で失敗',
  rejected: '端末が拒否', expired: '期限切れ（端末の報告なし）', cancelled: '取消（送信前）', unknown: '不明（結果を確認できません）',
}
const DELIVERY_TEXT: Record<string, string> = {
  pending: '送信待ち', leased: '端末が受信中', delivered: '端末へ送信済み', not_delivered: '送信されずに終了',
}
const QUALITY_TEXT: Record<string, string> = {
  not_applicable: '対象外', awaiting_observations: '計測待ち', observed: '計画どおりに計測中', unverifiable: '確認できません',
}
export const applyText = (s: string) => APPLY_TEXT[s] ?? s
export const deliveryText = (s: string, outcome?: string | null) =>
  s === 'pending' && outcome === 'waiting_for_recording' ? '記録待ち（次の記録が始まると送信）' : DELIVERY_TEXT[s] ?? s
export const qualityText = (q: PlanCommand['stages']['quality']) => (QUALITY_TEXT[q.state] ?? q.state) + (q.synthetic ? '（試験データ）' : '')

/** Most advanced command (latest issued) drives the summary; every command is listed separately too. */
export function lifecycle(d: Pick<PlanDetail, 'state' | 'approval' | 'commands' | 'history' | 'outcome'>): Step[] {
  const approvedEver = d.history.some((h) => h.decision === 'approved') || d.approval.approval_scope_id !== null
  const stopped = d.state === 'rejected' || d.state === 'revoked' || d.state === 'superseded' || d.state === 'expired'
  const cmd = d.commands[d.commands.length - 1]
  const steps: Step[] = [
    { key: 'draft', title: '計画', state: 'done', text: '下書きとして保存済み' },
    {
      key: 'approval', title: d.approval.basis === 'direct_request' ? '受付' : '承認', text: d.approval.basis === 'direct_request' ? `自動で受付${d.state === 'revoked' ? '・その後取消' : ''}` : approvedEver ? `承認済み${d.state === 'revoked' ? '（その後取消）' : d.state === 'expired' ? '（承認の期限切れ）' : d.state === 'superseded' ? '（別の計画に置き換え）' : ''}` : d.state === 'rejected' ? '却下' : stopped ? `未承認のまま${STATE_LABEL[d.state].text}` : '承認待ち',
      state: approvedEver ? (d.state === 'revoked' ? 'stopped' : 'done') : stopped ? 'stopped' : 'current',
    },
    { key: 'queued', title: '送信', state: 'todo', text: '未登録' },
    { key: 'device', title: '端末の適用', state: 'todo', text: '—' },
    { key: 'observed', title: '計測の確認', state: 'todo', text: '—' },
  ]
  if (!cmd) {
    if (approvedEver && d.state === 'approved') { steps[2].state = 'current'; steps[2].text = '未登録' }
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
  { value: 3600, text: '1時間' }, { value: 6 * 3600, text: '6時間' }, { value: 86400, text: '1日' }, { value: 7 * 86400, text: '7日' },
]
export const APPROVAL_OPTIONS = [
  { value: 900, text: '15分' }, { value: 3600, text: '1時間' }, { value: 6 * 3600, text: '6時間' }, { value: 86400, text: '24時間' },
]

/** Client-side pre-check only (the server validates again and stores problems on the draft). */
export function checkDraft(purpose: string, sel: Selection[], catalog: PlannableParameter[], limits: PlanLimits | null): DraftCheck {
  const errors: string[] = []; const warnings: string[] = []
  const p = purpose.trim()
  if (!p) errors.push('目的を入力してください')
  else if (p.length > PURPOSE_MAX) errors.push(`目的は${PURPOSE_MAX}文字以内にしてください`)
  if (!sel.length) errors.push('計測項目を1つ以上選んでください')
  const byId = new Map(catalog.map((c) => [c.parameter_id, c]))
  const counts: Record<string, number> = {}
  for (const s of sel) {
    const c = byId.get(s.parameter_id)
    if (!c) { errors.push(`${s.parameter_id}: この車両では計測できません`); continue }
    counts[c.sensor_kind] = (counts[c.sensor_kind] ?? 0) + 1
    if (c.availability === 'unsupported') errors.push(`${s.parameter_id}: 非対応の項目です`)
    else if (!c.verified) warnings.push(`${s.parameter_id}: 読み取れるか未確認です`)
    if (s.rate_hz !== null && !(Number.isFinite(s.rate_hz) && s.rate_hz > 0)) errors.push(`${s.parameter_id}: 周期は正の数か空欄にしてください`)
    else if (s.rate_hz !== null && s.rate_hz > c.max_rate_hz) errors.push(`${s.parameter_id}: 周期が上限 ${c.max_rate_hz} Hz を超えています`)
  }
  if (limits) {
    for (const [k, n] of Object.entries(counts)) {
      const cap = limits.per_sensor[k as keyof PlanLimits['per_sensor']]?.max_parameters
      if (cap !== undefined && n > cap) errors.push(`${k.toUpperCase()} の項目数 ${n} が上限 ${cap} を超えています`)
    }
    if (sel.length > limits.max_total_parameters) errors.push(`項目数 ${sel.length} が全体の上限 ${limits.max_total_parameters} を超えています`)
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
