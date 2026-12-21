import { describe, expect, it } from 'vitest'
import { PRESETS, resolvePreset } from '@/features/analysis/presets'
import type { Parameter } from '@/shared/api'

const p = (id: string, name: string, unit = 'x', sensor = 'ecu'): Parameter => ({
  parameter_id: id, name, unit, sensor_kind: sensor, units_seen: [unit], unit_conflict: false,
  capability: null, is_position: id === 'gnss.latitude' || id === 'gnss.longitude', profile_revision_ids: [],
})

describe('presets', () => {
  it('resolves by id first, then by reported name; missing stays null', () => {
    const params = [p('P8', 'Engine Speed', 'rpm'), p('E7', 'Feedback Knock Correction (4-byte)*', 'degrees')]
    const knock = resolvePreset(PRESETS.find((x) => x.key === 'knock_fuel')!, params)
    expect(knock.find((r) => r.label === 'FBKC')?.parameter?.parameter_id).toBe('E7')
    expect(knock.find((r) => r.label === 'FLKC')?.parameter).toBeNull()
    const engine = resolvePreset(PRESETS.find((x) => x.key === 'engine')!, params)
    expect(engine[0].parameter?.parameter_id).toBe('P8')
    expect(engine.filter((r) => r.parameter === null).length).toBe(4)
  })
  it('never resolves a position parameter', () => {
    const params = [p('gnss.latitude', 'GNSS latitude', 'deg', 'gnss')]
    for (const preset of PRESETS) {
      for (const r of resolvePreset(preset, params)) expect(r.parameter).toBeNull()
    }
  })
})
