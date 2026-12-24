import { describe, expect, it } from 'vitest'
import { buildBody, CUSTOM, outcomeLabel, reasonText, refusalText, type DisplayForm, type DisplayRequestView } from './model'

const form: DisplayForm = { choice: 'engine', items: [], name: '', after: null, device: null, expires: 3600 }
const view = (reason: string | null) => ({ reason }) as DisplayRequestView

describe('display model', () => {
  it('sends either a built-in preset or items, never both', () => {
    expect(buildBody('v', form)).toEqual({ vehicle_id: 'v', preset_id: 'engine', after_plan_revision_id: null, device_id: null, expires_in_seconds: 3600 })
    expect(buildBody('v', { ...form, after: 'p', expires: null })).not.toHaveProperty('expires_in_seconds')
    const b = buildBody('v', { ...form, choice: CUSTOM, items: ['ecu.boost'], name: ' 過給圧 ', after: 'p' })
    expect(b).toMatchObject({ name: '過給圧', widgets: [{ parameterId: 'ecu.boost' }], after_plan_revision_id: 'p' })
    expect(b).not.toHaveProperty('preset_id')
  })
  it('is incomplete without a vehicle, items or a name', () => {
    expect(buildBody(null, form)).toBeNull()
    expect(buildBody('v', { ...form, choice: CUSTOM, name: 'x' })).toBeNull()
    expect(buildBody('v', { ...form, choice: CUSTOM, items: ['ecu.boost'] })).toBeNull()
  })
  it('never words a request as shown before the device reported it', () => {
    for (const o of ['waiting_for_measurement', 'waiting_for_device', 'fetched_by_device', 'held']) expect(outcomeLabel(o).tone).not.toBe('success')
    expect(outcomeLabel('applied').tone).toBe('success')
  })
  it('explains known reasons and passes unknown ones through', () => {
    expect(reasonText(view('stop_state_unknown'))).toContain('停車を確認できない')
    expect(reasonText(view('something_new'))).toBe('something_new')
    expect(reasonText(view(null))).toBe('')
    expect(refusalText({ accepted: false, reason: 'validation_failed', message: 'x', audit_recorded: true, problems: [{ code: 'UNIT_MISMATCH', parameter_id: 'P8' }] })).toContain('P8: UNIT_MISMATCH')
  })
})
