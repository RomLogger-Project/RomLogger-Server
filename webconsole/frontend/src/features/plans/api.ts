// Typed calls to the plans endpoints through the shared admin client (shared contract §4).
// Identifiers are validated as UUIDs before they are put in a path.
import { tx } from '@/shared/i18n'
import { AdminError, adminGet, adminPost } from '@/shared/adminClient'
import type {
  ApplyRequest, ApplyResponse, ApproveRequest, ApproveResponse, DecisionResponse, DraftRequest, DraftResponse, IssueRequest,
  IssueResponse, PlanDetail, PlanListResponse, PlannableResponse, PlanStateFilter, SensorKind,
} from './types'

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function isUuid(v: unknown): v is string { return typeof v === 'string' && UUID_RE.test(v) }

function id(v: string): string {
  if (!isUuid(v)) throw new AdminError(0, 'invalid_argument', tx('plans.theIdIsInvalid'))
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
      timeout: tx('plans.theManagementServerIsNot'),
      network: tx('common.cannotConnectToTheManagement'),
      admin_unavailable: tx('common.cannotConnectToTheManagement'),
      not_found: tx('plans.notFound'),
      conflict: tx('plans.thisCannotBeDoneIn'),
      invalid_argument: tx('plans.theInputWasNotAccepted'),
      limit_exceeded: tx('plans.overTheLimit'),
      forbidden: tx('plans.youDoNotHavePermission'),
      unauthorized: tx('common.pleaseLogInAgain'),
      csrf_rejected: tx('plans.reloadThePageAndTry'),
      unavailable: tx('plans.theServerCannotConnectTo'),
    }
    const head = base[e.code] ?? tx('common.errorHttp', { status: e.status || '—' })
    return e.message && e.message !== head ? tx('common.joinTitleDescription', { title: head, description: e.message }) : head
  }
  return (e as Error)?.message ?? String(e)
}
