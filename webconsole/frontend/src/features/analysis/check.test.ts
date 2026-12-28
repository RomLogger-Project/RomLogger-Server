import { describe, expect, it } from 'vitest'
import type { Series } from '@/shared/api'
import type { Finding } from './analysisApi'
import { buildCheckChart, outsideData } from './checkChart'
import { barOf, findingText, limitText, rangeText, roleName, valueText } from './checkText'
import { oneAtATime } from './queue'

const at = (s: number) => new Date(Date.UTC(2026, 11, 23, 8, 49, s)).toISOString()
const fell: Finding = {
  check: 'iam', kind: 'fell', from: at(5), to: at(59), worst: 0.25, limit: { min: 1, max: null }, unit: 'multiplier', last: 0.3125, recovered: false,
  fall: { at: at(5), before: 0.8125, after: 0.25 },
  related: [{ check: 'knock', from: at(-16), to: at(4), count: 2, worst: -8, limit: { min: -2.8, max: null }, unit: 'deg' }],
  evidence: { from: at(-20), to: at(35), parameter_ids: ['iam', 'knock'] },
}

describe('finding in words', () => {
  it('says what fell, when, and what came before it', () => {
    const t = findingText(fell, 'Asia/Tokyo')
    expect(t.title).toBe('ノック補正のあと、点火時期の学習値（IAM）が下がった')
    expect([t.big, t.when]).toEqual(['0.81 → 0.25', '17:49:05 に低下'])
    expect(t.facts).toEqual(['目安 1 以上', '低下の前 21 秒以内に、ノック補正が 2 回目安を外れた（最も大きいところで -8°）。', '記録の最後の値は 0.31。'])
  })
  it('gives count and length for a value outside its range', () => {
    const t = findingText({ check: 'coolant', kind: 'outside', from: at(1), to: at(20), worst: 108, limit: { min: null, max: 102 }, unit: 'C', episode_count: 2, longest_seconds: 19, related: [], evidence: fell.evidence }, 'UTC')
    expect([t.title, t.big, t.when, t.facts.length]).toEqual(['水温が高い', '108℃', '08:49:01 から 08:49:20', 2])
  })
  it('names the items that are only read to notice wrong readings', () => {
    expect([roleName('intake_temp'), roleName('speed'), roleName('other')]).toEqual(['吸気温', '車速（ECU）', undefined])
  })
  it('writes ranges with their unit', () => {
    expect(limitText({ min: -20, max: 20 }, '%')).toBe('目安 -20〜20 %')
    expect(rangeText(-8, 0, 'deg')).toBe('-8〜0°')
    expect(valueText(1, 'multiplier')).toBe('1')
  })
})

describe('bar of a check', () => {
  it('extends an open limit to the end of the axis', () => {
    const b = barOf({ min: 1, max: null }, 0.25, 0.8125)
    expect(b.usual[1]).toBe(100)
    expect(b.seen[1]).toBeLessThan(b.usual[0])
  })
  it('works when every value is the same', () => {
    const b = barOf({ min: 1, max: null }, 1, 1)
    for (const v of [...b.usual, ...b.seen]) expect(Number.isFinite(v)).toBe(true)
  })
})

describe('chart of a check', () => {
  const pts: [number, number][] = [[0, 0], [1000, -4], [2000, -8], [3000, 0]]
  it('colours only the samples outside the limit', () => {
    expect(outsideData(pts, { limit: { min: -2.8, max: null } })).toEqual([[0, null], [1000, -4], [2000, -8], [3000, null]])
    expect(outsideData(pts, { limit: { min: -2.8, max: null }, ranges: [[1500, 2500]] }).filter((p) => p[1] !== null)).toEqual([[2000, -8]])
  })
  it('draws one panel per parameter with values, red line only where a limit is known', () => {
    const s = (id: string, points: Series['points']): Series => ({ parameter_id: id, name: id, unit: 'u', sensor_kind: 'ecu', data: 'real', raw_count: points.length, downsampled: false, points, stats: null, missing_reason: null })
    const { option } = buildCheckChart({ series: [s('k', pts), s('rpm', pts), s('none', [])], limits: { k: { limit: { min: -2.8, max: null } } }, names: {}, bands: [[0, 1000]], tz: 'UTC', dark: false, compact: false })
    expect((option.grid as unknown[]).length).toBe(2)
    expect((option.series as unknown[]).length).toBe(3)
  })
})

describe('requests of a page', () => {
  it('run one after another, also after a failure', async () => {
    const log: string[] = []
    const job = (n: string, fail = false) => async () => { log.push(`+${n}`); await Promise.resolve(); log.push(`-${n}`); if (fail) throw new Error(n) }
    const r = await Promise.allSettled([oneAtATime(job('a', true)), oneAtATime(job('b'))])
    expect(r.map((x) => x.status)).toEqual(['rejected', 'fulfilled'])
    expect(log).toEqual(['+a', '-a', '+b', '-b'])
  })
})
