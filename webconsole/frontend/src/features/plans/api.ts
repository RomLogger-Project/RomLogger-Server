// Typed calls to the plans endpoints through the shared admin client (shared contract §4).
// Identifiers are validated as UUIDs before they are put in a path.
import { AdminError, adminGet, adminPost } from '@/shared/adminClient'
import type {
  ApplyRequest, ApplyResponse, ApproveRequest, ApproveResponse, DecisionResponse, DraftRequest, DraftResponse, IssueRequest,
  IssueResponse, PlanDetail, PlanListResponse, PlannableResponse, PlanStateFilter, SensorKind,
} from './types'

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function isUuid(v: unknown): v is string { return typeof v === 'string' && UUID_RE.test(v) }

function id(v: string): string {
  if (!isUuid(v)) throw new AdminError(0, 'invalid_argument', 'ID の形式が不正です')
  return v.toLowerCase()
}

export function listPath(q: { vehicleId?: string | null; state?: PlanStateFilter | null; limit?: number }): string {
  const p = new URLSearchParams()
  if (q.vehicleId) p.set('vehicle_id', id(q.vehicleId))
  if (q.state) p.set('state', q.state)
  if (q.limit) p.set('limit', String(q.limit))
  const s = p.toString()
  return s ? `plans?${s}` : 'plans'
}

export const plansApi = {
  plannable: (vehicleId: string, sensorKind?: SensorKind) =>
    adminGet<PlannableResponse>(`vehicles/${id(vehicleId)}/plannable-parameters${sensorKind ? `?sensor_kind=${sensorKind}` : ''}`),
  list: (q: Parameters<typeof listPath>[0]) => adminGet<PlanListResponse>(listPath(q)),
  detail: (planId: string) => adminGet<PlanDetail>(`plans/${id(planId)}`),
  createDraft: (body: DraftRequest) => adminPost<DraftResponse>('plans', body),
  apply: (body: ApplyRequest) => adminPost<ApplyResponse>('plans/apply', body),
  approve: (planId: string, body: ApproveRequest) => adminPost<ApproveResponse>(`plans/${id(planId)}/approve`, body),
  reject: (planId: string, reason: string | null) => adminPost<DecisionResponse>(`plans/${id(planId)}/reject`, { reason }),
  revoke: (planId: string, reason: string | null) => adminPost<DecisionResponse>(`plans/${id(planId)}/revoke`, { reason }),
  issue: (planId: string, body: IssueRequest) => adminPost<IssueResponse>(`plans/${id(planId)}/issue`, body),
}

/** User-facing message for an admin API error (never echoes request contents). */
export function errorText(e: unknown): string {
  if (e instanceof AdminError) {
    const base: Record<string, string> = {
      timeout: '管理APIが時間内に応答しません。操作が反映されたかは一覧を再読み込みして確認してください',
      network: '管理APIに接続できません',
      admin_unavailable: '管理APIが停止しているか到達できません',
      not_found: '対象が見つかりません（削除されたか、範囲外です）',
      conflict: '現在の状態ではこの操作はできません',
      invalid_argument: '入力内容が受け付けられませんでした',
      limit_exceeded: '上限を超えています',
      forbidden: 'この操作の権限がありません',
      unauthorized: '認証を確認できません。再度ログインしてください',
      csrf_rejected: 'リクエスト元を確認できないため拒否されました',
      unavailable: 'サーバーのDBに接続できません',
    }
    const head = base[e.code] ?? `エラー（HTTP ${e.status || '—'}）`
    return e.message && e.message !== head ? `${head}：${e.message}` : head
  }
  return (e as Error)?.message ?? String(e)
}
