import { describe, expect, it } from 'vitest'
import {
  availabilityLabel, buildDraft, checkConfirm, checkDraft, diffParameters, groupHash, lifecycle,
  parseRate, problemText,
} from './model'
import { isUuid, listPath } from './api'
import type { PlanCommand, PlanDetail, PlannableParameter, PlanLimits } from './types'

const HASH = '0123456789abcdef'.repeat(4)

describe('confirm hash (typed by the user)', () => {
  it('requires 12+ hex chars that prefix the content hash', () => {
    expect(checkConfirm('', HASH)).toBe('empty')
    expect(checkConfirm('0123456789a', HASH)).toBe('short')
    expect(checkConfirm('0123456789ag', HASH)).toBe('not_hex')
    expect(checkConfirm('0123456789aa', HASH)).toBe('mismatch')
    expect(checkConfirm('0123456789ab', HASH)).toBe('ok')
    expect(checkConfirm(' 0123 4567 89AB ', HASH)).toBe('ok') // spaces and case ignored
    expect(checkConfirm(HASH, HASH)).toBe('ok')
  })
  it('groups for reading', () => { expect(groupHash('0123456789ab')).toBe('0123 4567 89ab') })
})

describe('availability is never shown as supported unless verified', () => {
  it('labels', () => {
    expect(availabilityLabel('verified_readable', true).tone).toBe('success')
    expect(availabilityLabel('verified_readable', false).text).toBe('未確認')
    expect(availabilityLabel('possibly_supported').tone).toBe('warning')
    expect(availabilityLabel('defined').text).toContain('未確認')
    expect(availabilityLabel('something_new').text).toContain('未確認')
    expect(availabilityLabel('unsupported').tone).toBe('error')
  })
  it('problem texts', () => {
    expect(problemText({ severity: 'error', code: 'RATE_TOO_HIGH', parameter_id: 'P8', max_rate_hz: 10 })).toContain('10 Hz')
    expect(problemText({ severity: 'error', code: 'TOO_MANY_PARAMETERS', sensor_kind: 'ecu', count: 21, max_parameters: 20 })).toContain('ECU')
    expect(problemText({ severity: 'warning', code: 'X_NEW' })).toBe('X_NEW')
    expect(problemText({ severity: 'error', code: 'KLINE_CAPACITY', count: 8, requested_rate_hz: 8, max_rate_hz: 6.7 })).toContain('6.7 Hz 以下')
    expect(problemText({ severity: 'error', code: 'MIXED_RATES', sensor_kind: 'ecu', rates_hz: [2, 3] })).toContain('2、3 Hz')
  })
})

describe('before/after', () => {
  it('marks added, removed and changed rates', () => {
    const rows = diffParameters(
      [{ parameter_id: 'P8', rate_hz: 5 }, { parameter_id: 'P13', rate_hz: null }, { parameter_id: 'P2', rate_hz: 1 }],
      [{ parameter_id: 'P8', rate_hz: 10 }, { parameter_id: 'P13', rate_hz: null }, { parameter_id: 'P9', rate_hz: 2 }],
    )
    expect(Object.fromEntries(rows.map((r) => [r.parameter_id, r.kind]))).toEqual({ P8: 'rate_changed', P13: 'same', P9: 'added', P2: 'removed' })
  })
  it('without a base everything is plain', () => {
    expect(diffParameters(null, [{ parameter_id: 'P8', rate_hz: 1 }])[0].kind).toBe('same')
  })
})

function plan(over: Partial<PlanDetail>): Pick<PlanDetail, 'state' | 'approval' | 'commands' | 'history'> {
  return { state: 'draft', approval: { state: 'pending', approval_scope_id: null, expires_at: null }, commands: [], history: [], ...over }
}
const cmd = (delivery: string, application: string, quality: string, synthetic = false): PlanCommand => ({
  command_id: 'c', device_id: 'd', status: 'x', updated_at: '', expires_at: '',
  stages: { accepted: 'approved', delivery, application, quality: { state: quality, synthetic } },
})
const approved = { state: 'approved' as const, approval_scope_id: 's', expires_at: '2026-12-21T02:00:00Z' }
const by = (steps: ReturnType<typeof lifecycle>) => Object.fromEntries(steps.map((s) => [s.key, s.state]))

describe('lifecycle keeps approval, queue, device report and observation separate', () => {
  it('draft: only approval pending', () => {
    expect(by(lifecycle(plan({})))).toEqual({ draft: 'done', approval: 'current', queued: 'todo', device: 'todo', observed: 'todo' })
  })
  it('approved without a command is not delivered', () => {
    const s = lifecycle(plan({ state: 'approved', approval: approved }))
    expect(by(s)).toMatchObject({ approval: 'done', queued: 'current', device: 'todo' })
  })
  it('queued is not applied', () => {
    const s = lifecycle(plan({ state: 'approved', approval: approved, commands: [cmd('pending', 'not_started', 'not_applicable')] }))
    expect(by(s)).toMatchObject({ queued: 'current', device: 'todo', observed: 'na' })
    expect(s[2].text).toContain('送信待ち')
    const w = lifecycle(plan({ state: 'approved', approval: approved, outcome: 'waiting_for_recording', commands: [cmd('pending', 'not_started', 'not_applicable')] }))
    expect(w[2]).toMatchObject({ state: 'current', text: expect.stringContaining('記録待ち') })
  })
  it('device ACK is not application, applied is not observed', () => {
    expect(by(lifecycle(plan({ state: 'approved', approval: approved, commands: [cmd('delivered', 'received', 'not_applicable')] }))))
      .toMatchObject({ queued: 'done', device: 'current' })
    const s = lifecycle(plan({ state: 'approved', approval: approved, commands: [cmd('delivered', 'applied_unverified', 'awaiting_observations', true)] }))
    expect(by(s)).toMatchObject({ device: 'done', observed: 'current' })
    expect(s[4].text).toContain('試験データ')
  })
  it('rejected and revoked stop', () => {
    expect(by(lifecycle(plan({ state: 'rejected', history: [{ decision: 'rejected', decided_at: '', decided_by: null, reason: null, approval_expires_at: null }] }))))
      .toMatchObject({ approval: 'stopped', queued: 'na' })
    const s = lifecycle(plan({ state: 'revoked', approval: { ...approved, state: 'revoked' }, commands: [cmd('not_delivered', 'cancelled', 'not_applicable')] }))
    expect(by(s)).toMatchObject({ approval: 'stopped', queued: 'stopped', device: 'stopped' })
  })
})

const cat: PlannableParameter[] = [
  { parameter_id: 'P8', name: 'Engine Speed', unit: 'rpm', sensor_kind: 'ecu', availability: 'verified_readable', verified: true, max_rate_hz: 10 },
  { parameter_id: 'P13', name: 'TPS', unit: '%', sensor_kind: 'ecu', availability: 'possibly_supported', verified: false, max_rate_hz: 10 },
  { parameter_id: 'P99', name: 'X', unit: null, sensor_kind: 'ecu', availability: 'unsupported', verified: false, max_rate_hz: 10 },
]
const limits: PlanLimits = { max_parameters: 1, max_rate_hz: 10, max_total_parameters: 50, per_sensor: { ecu: { max_parameters: 1, max_rate_hz: 10 }, gnss: { max_parameters: 5, max_rate_hz: 10 }, imu: { max_parameters: 6, max_rate_hz: 50 } } }

describe('draft pre-check and body', () => {
  it('accepts a verified parameter', () => {
    expect(checkDraft('目的', [{ parameter_id: 'P8', rate_hz: 5 }], cat, null)).toEqual({ ok: true, errors: [], warnings: [] })
  })
  it('warns on unverified, rejects unsupported / too fast / bad rate / unknown / empty', () => {
    expect(checkDraft('x', [{ parameter_id: 'P13', rate_hz: null }], cat, null)).toMatchObject({ ok: true, warnings: [expect.stringContaining('未確認')] })
    expect(checkDraft('x', [{ parameter_id: 'P99', rate_hz: null }], cat, null).ok).toBe(false)
    expect(checkDraft('x', [{ parameter_id: 'P8', rate_hz: 11 }], cat, null).ok).toBe(false)
    expect(checkDraft('x', [{ parameter_id: 'P8', rate_hz: Number.NaN }], cat, null).ok).toBe(false)
    expect(checkDraft('x', [{ parameter_id: 'P8', rate_hz: 0 }], cat, null).ok).toBe(false)
    expect(checkDraft('x', [{ parameter_id: 'NOPE', rate_hz: null }], cat, null).ok).toBe(false)
    expect(checkDraft(' ', [], cat, null).errors).toHaveLength(2)
    expect(checkDraft('x'.repeat(501), [{ parameter_id: 'P8', rate_hz: null }], cat, null).ok).toBe(false)
  })
  it('applies per-sensor limits', () => {
    expect(checkDraft('x', [{ parameter_id: 'P8', rate_hz: null }, { parameter_id: 'P13', rate_hz: null }], cat, limits).ok).toBe(false)
  })
  it('builds the exact request body', () => {
    expect(buildDraft('v', '  a   b ', [{ parameter_id: 'P8', rate_hz: null }], 3600, null))
      .toEqual({ vehicle_id: 'v', purpose: 'a b', parameters: [{ parameter_id: 'P8', rate_hz: null }], base_plan_revision_id: null, expires_in_seconds: 3600 })
  })
  it('parses rates', () => {
    expect(parseRate('')).toBeNull(); expect(parseRate(' 2.5 ')).toBe(2.5); expect(parseRate('abc')).toBeNaN()
  })
})

describe('api paths', () => {
  const V = '11111111-2222-4333-8444-555555555555'
  it('validates ids and builds queries', () => {
    expect(isUuid(V)).toBe(true); expect(isUuid('../x')).toBe(false)
    expect(listPath({})).toBe('plans')
    expect(listPath({ vehicleId: V, state: 'pending', limit: 100 })).toBe(`plans?vehicle_id=${V}&state=pending&limit=100`)
    expect(() => listPath({ vehicleId: 'x/y' })).toThrow()
  })
})
