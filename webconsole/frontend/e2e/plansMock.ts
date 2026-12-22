// In-browser stand-in for the admin API (docs/interfaces/admin_api_v1_plans.md) used by the
// plans E2E. It intercepts /api/status (admin: 'ok') and /api/admin/*, keeps plan state in
// memory and records every POST so the test can assert exactly what the UI sent.
// POSTs must carry the logged-in session's CSRF token (web_auth_v1 §4.3; see login.ts).
import type { Page, Request } from '@playwright/test'
import { csrfOf } from './login'

export interface Posted { path: string; body: Record<string, unknown>; headers: Record<string, string> }

const HASH_A = 'a1b2c3d4e5f6' + '0'.repeat(52)
const HASH_B = 'b7c8d9e0f1a2' + '1'.repeat(52)
export const IDS = {
  mcpDraft: '00000000-0000-4000-8000-00000000000a',
  badDraft: '00000000-0000-4000-8000-00000000000b',
  newDraft: '00000000-0000-4000-8000-00000000000c',
  device: '00000000-0000-4000-8000-0000000000d1',
}
export const CONFIRM_A = HASH_A.slice(0, 12)

const CATALOG = [
  { parameter_id: 'P8', name: 'Engine Speed', unit: 'rpm', sensor_kind: 'ecu', availability: 'verified_readable', verified: true, max_rate_hz: 10 },
  { parameter_id: 'P13', name: 'Throttle Opening Angle', unit: '%', sensor_kind: 'ecu', availability: 'possibly_supported', verified: false, max_rate_hz: 10 },
  { parameter_id: 'P99', name: 'Unsupported X', unit: null, sensor_kind: 'ecu', availability: 'unsupported', verified: false, max_rate_hz: 10 },
  { parameter_id: 'gnss.speed', name: 'gnss.speed', unit: 'm/s', sensor_kind: 'gnss', availability: 'defined', verified: false, max_rate_hz: 10 },
]
const LIMITS = { max_parameters: 20, max_rate_hz: 10, max_total_parameters: 50, per_sensor: { ecu: { max_parameters: 20, max_rate_hz: 10 }, gnss: { max_parameters: 5, max_rate_hz: 10 }, imu: { max_parameters: 6, max_rate_hz: 50 } } }

type Plan = Record<string, any>

export function installPlansMock(page: Page, vehicle: { id: string; name: string }, opts: { simulatedDevices?: boolean; failApprove?: boolean } = {}) {
  const posted: Posted[] = []
  const now = Date.now()
  const iso = (ms: number) => new Date(ms).toISOString()
  const plans = new Map<string, Plan>()
  const base = (id: string, hash: string, extra: Plan): Plan => ({
    plan_revision_id: id, task_id: id.replace(/.$/, 'f'), vehicle_id: vehicle.id, vehicle_display_name: vehicle.name,
    revision_number: 1, state: 'draft', purpose: '', content_hash: hash, confirm_hash: hash.slice(0, 12),
    validation: { ok: true, problems: [] }, draft_expires_at: iso(now + 3600e3),
    approval: { state: 'pending', approval_scope_id: null, expires_at: null }, parameters: [], commands: [],
    created_by: { origin: 'mcp', hint: '3f2a9c1b7d4e' }, created_at: iso(now - 60e3), capability_snapshot_id: null,
    base: null, task_revisions: [], history: [], available_actions: ['approve', 'reject'],
    delivery: { simulated_devices: opts.simulatedDevices === false ? [] : [{ device_id: IDS.device, plan_delivery_mode: 'simulated' }], command_claim_enabled: false, simulated_delivery_enabled: false },
    ...extra,
  })
  plans.set(IDS.mcpDraft, base(IDS.mcpDraft, HASH_A, {
    purpose: '加速時の点火時期を確認（AI提案）',
    parameters: [
      { parameter_id: 'P8', name: 'Engine Speed', unit: 'rpm', sensor_kind: 'ecu', rate_hz: 10, availability: 'verified_readable', verified: true },
      { parameter_id: 'P13', name: 'Throttle Opening Angle', unit: '%', sensor_kind: 'ecu', rate_hz: 5, availability: 'possibly_supported', verified: false },
    ],
    validation: { ok: true, problems: [{ severity: 'warning', code: 'UNVERIFIED_CAPABILITY', parameter_id: 'P13', availability: 'possibly_supported' }] },
    base: { plan_revision_id: '00000000-0000-4000-8000-000000000009', parameters: [{ parameter_id: 'P8', rate_hz: 5 }, { parameter_id: 'P2', rate_hz: 1 }] },
  }))
  plans.set(IDS.badDraft, base(IDS.badDraft, HASH_B, {
    purpose: '上限超過の案', created_by: { origin: 'web_admin', hint: '0badc0ffee00' }, available_actions: ['reject'],
    parameters: [{ parameter_id: 'P8', name: 'Engine Speed', unit: 'rpm', sensor_kind: 'ecu', rate_hz: 50, availability: 'verified_readable', verified: true }],
    validation: { ok: false, problems: [{ severity: 'error', code: 'RATE_TOO_HIGH', parameter_id: 'P8', max_rate_hz: 10 }] },
  }))
  for (const p of plans.values()) p.task_revisions = [{ plan_revision_id: p.plan_revision_id, revision_number: 1, created_at: p.created_at }]

  const json = (status: number, body: unknown) => ({ status, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body: JSON.stringify(body) })
  const err = (status: number, code: string, message: string) => json(status, { error: { code, message } })
  const listItem = (p: Plan) => ({
    plan_revision_id: p.plan_revision_id, task_id: p.task_id, vehicle_id: p.vehicle_id, vehicle_display_name: p.vehicle_display_name,
    revision_number: p.revision_number, state: p.state, approval_state: p.approval.state, purpose: p.purpose,
    parameter_count: p.parameters.length, validation_ok: p.validation.ok, content_hash: p.content_hash,
    base_plan_revision_id: p.base?.plan_revision_id ?? null, created_by: p.created_by, created_at: p.created_at,
    draft_expires_at: p.draft_expires_at, approval_expires_at: p.approval.expires_at, available_actions: p.available_actions,
  })

  page.route('**/api/status', async (route) => {
    const r = await route.fetch()
    route.fulfill({ response: r, json: { ...(await r.json()), admin: 'ok' } })
  })
  page.route('**/api/admin/**', async (route) => {
    const req: Request = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace(/^\/api\/admin\//, '')
    if (req.method() === 'POST') {
      const headers = req.headers()
      if (!csrfOf(page) || headers['x-romlogger-csrf'] !== csrfOf(page) || !headers['content-type']?.startsWith('application/json')) return route.fulfill(err(403, 'csrf_rejected', 'csrf'))
      posted.push({ path, body: req.postDataJSON(), headers })
    }
    const body = req.method() === 'POST' ? req.postDataJSON() : null
    let m: RegExpMatchArray | null
    if (req.method() === 'GET' && (m = path.match(/^vehicles\/([^/]+)\/plannable-parameters$/))) {
      return route.fulfill(m[1] === vehicle.id ? json(200, { parameters: CATALOG, limits: LIMITS, capability_snapshot_id: null }) : err(404, 'not_found', 'Vehicle not found'))
    }
    if (req.method() === 'GET' && path === 'plans') {
      const st = url.searchParams.get('state')
      const want = st === 'pending' ? 'draft' : st
      const list = [...plans.values()].filter((p) => !want || p.state === want).sort((a, b) => b.created_at.localeCompare(a.created_at))
      return route.fulfill(json(200, { plans: list.map(listItem), truncated: false }))
    }
    if (req.method() === 'POST' && path === 'plans') {
      const p = base(IDS.newDraft, 'c'.repeat(64), {
        purpose: body.purpose, created_by: { origin: 'web_admin', hint: 'aaaaaaaaaaaa' }, created_at: iso(Date.now()),
        parameters: body.parameters.map((x: any) => ({ ...CATALOG.find((c) => c.parameter_id === x.parameter_id), rate_hz: x.rate_hz })),
      })
      p.task_revisions = [{ plan_revision_id: p.plan_revision_id, revision_number: 1, created_at: p.created_at }]
      plans.set(p.plan_revision_id, p)
      return route.fulfill(json(201, { plan_revision_id: p.plan_revision_id, state: 'draft', content_hash: p.content_hash, validation: p.validation, approval: { required: true, state: 'pending' }, audit_recorded: true }))
    }
    if (req.method() === 'POST' && path === 'plans/apply') {
      const rates = [...new Set(body.parameters.map((x: any) => x.rate_hz))]
      if (rates.length > 1) return route.fulfill(json(200, { accepted: false, state: 'refused', reason: 'validation_failed', message: 'x', problems: [{ severity: 'error', code: 'MIXED_RATES', sensor_kind: 'ecu', rates_hz: rates }], audit_recorded: true }))
      const exp = iso(Date.now() + 900e3); const scope = '00000000-0000-4000-8000-0000000000e2'
      const by = { origin: 'web_admin', hint: 'aaaaaaaaaaaa' }
      const p = base(IDS.newDraft, 'd'.repeat(64), {
        state: 'approved', purpose: body.purpose, created_by: by, created_at: iso(Date.now()), available_actions: ['issue', 'revoke'],
        approval: { state: 'approved', approval_scope_id: scope, expires_at: exp, basis: 'direct_request' },
        parameters: body.parameters.map((x: any) => ({ ...CATALOG.find((c) => c.parameter_id === x.parameter_id), rate_hz: x.rate_hz })),
        history: [{ decision: 'approved', decided_at: iso(Date.now()), decided_by: { ...by, automatic: true }, reason: 'x', approval_expires_at: exp }],
        commands: [{ command_id: '00000000-0000-4000-8000-0000000000c2', device_id: IDS.device, status: 'queued', updated_at: iso(Date.now()), expires_at: exp, stages: { accepted: 'approved', delivery: 'pending', application: 'not_started', quality: { state: 'not_applicable' } } }],
      })
      plans.set(p.plan_revision_id, p)
      return route.fulfill(json(200, { accepted: true, state: 'queued', plan_revision_id: p.plan_revision_id, expires_at: exp, audit_recorded: true }))
    }
    m = path.match(/^plans\/([^/]+)(?:\/(approve|reject|revoke|issue))?$/)
    const p = m ? plans.get(m[1]) : undefined
    if (!m || !p) return route.fulfill(err(404, 'not_found', 'Plan not found'))
    if (req.method() === 'GET' && !m[2]) return route.fulfill(json(200, p))
    const decide = (decision: string, extra: Plan = {}) => p.history.push({ decision, decided_at: iso(Date.now()), decided_by: { origin: 'web_admin', hint: 'aaaaaaaaaaaa' }, reason: body.reason ?? null, approval_expires_at: null, ...extra })
    switch (m[2]) {
      case 'approve': {
        if (opts.failApprove) return route.fulfill(err(409, 'conflict', 'Only a current, unexpired draft can be approved'))
        if (!p.available_actions.includes('approve')) return route.fulfill(err(409, 'conflict', 'Only a current, unexpired draft can be approved'))
        if (typeof body.confirm_hash !== 'string' || body.confirm_hash.length < 12 || !p.content_hash.startsWith(body.confirm_hash.toLowerCase())) return route.fulfill(err(422, 'invalid_argument', 'confirm_hash does not match'))
        if (p.validation.problems.some((x: any) => x.code === 'UNVERIFIED_CAPABILITY') && body.accept_unverified !== true) return route.fulfill(err(409, 'conflict', 'Unverified parameters must be accepted'))
        const exp = iso(Date.now() + body.approval_seconds * 1000)
        Object.assign(p, { state: 'approved', approval: { state: 'approved', approval_scope_id: '00000000-0000-4000-8000-0000000000e1', expires_at: exp }, available_actions: ['issue', 'revoke'] })
        decide('approved', { approval_expires_at: exp })
        return route.fulfill(json(200, { state: 'approved', approval_scope_id: p.approval.approval_scope_id, expires_at: exp, accepted_unverified_parameter_ids: body.accept_unverified ? ['P13'] : [], previous_plan_revision_id: null, audit_recorded: true }))
      }
      case 'reject':
        if (!p.available_actions.includes('reject')) return route.fulfill(err(409, 'conflict', 'not a draft'))
        Object.assign(p, { state: 'rejected', approval: { ...p.approval, state: 'rejected' }, available_actions: [] }); decide('rejected')
        return route.fulfill(json(200, { state: 'rejected', audit_recorded: true }))
      case 'revoke':
        if (!p.available_actions.includes('revoke')) return route.fulfill(err(409, 'conflict', 'not approved'))
        Object.assign(p, { state: 'revoked', approval: { ...p.approval, state: 'revoked' }, available_actions: [] })
        p.commands = p.commands.map((c: Plan) => ({ ...c, status: 'cancelled', stages: { ...c.stages, delivery: 'not_delivered', application: 'cancelled' } }))
        decide('revoked')
        return route.fulfill(json(200, { state: 'revoked', cancelled_command_ids: p.commands.map((c: Plan) => c.command_id), audit_recorded: true }))
      case 'issue':
        if (!p.available_actions.includes('issue') || p.commands.length) return route.fulfill(err(409, 'conflict', 'already issued'))
        p.commands.push({ command_id: '00000000-0000-4000-8000-0000000000c1', device_id: body.device_id, status: 'queued', updated_at: iso(Date.now()), expires_at: iso(Date.now() + 900e3), stages: { accepted: 'approved', delivery: 'pending', application: 'not_started', quality: { state: 'not_applicable' } } })
        return route.fulfill(json(201, { status: 'queued', command_id: '00000000-0000-4000-8000-0000000000c1', audit_recorded: true }))
    }
    return route.fulfill(err(404, 'not_found', 'no route'))
  })
  return { posted, plans }
}
