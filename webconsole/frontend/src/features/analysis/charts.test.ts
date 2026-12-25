import { describe, expect, it } from 'vitest'
import type { Series, TrackPoint } from '@/shared/api'
import { addDays, isDate, localInputToUtcIso, utcToLocalInput } from '@/shared/datetime'
import { buildChart, commonRanges, effectiveLayout, gapsOf, nearestSample, toLineData } from '@/features/analysis/seriesChart'
import { nearestByPosition, nearestByTime, speedSeries } from '@/features/trips/track'

describe('datetime', () => {
  it('converts wall clock in the display TZ to UTC and back', () => {
    expect(localInputToUtcIso('2026-12-10T09:00', 'Asia/Tokyo')).toBe('2026-12-10T00:00:00Z')
    expect(localInputToUtcIso('2026-12-11T00:20:30', 'Asia/Tokyo')).toBe('2026-12-10T15:20:30Z')
    expect(utcToLocalInput('2026-12-10T15:20:30Z', 'Asia/Tokyo')).toBe('2026-12-11T00:20:30')
    expect(localInputToUtcIso('2026-07-01T12:00', 'America/New_York')).toBe('2026-07-01T16:00:00Z')
    expect(localInputToUtcIso('bad', 'Asia/Tokyo')).toBeNull()
  })
  it('does date arithmetic across month and year ends', () => {
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
    expect(isDate('2026-12-10')).toBe(true)
    expect(isDate('2026-1-1')).toBe(false)
  })
})

const mk = (id: string, unit: string, points: Series['points']): Series => ({
  parameter_id: id, name: id, unit, sensor_kind: 'ecu', data: 'real', raw_count: points.length, downsampled: false,
  points, stats: null, missing_reason: null,
})

describe('seriesChart', () => {
  it('keeps null breaks as null values (never joined)', () => {
    const d = toLineData([[0, 1], [1000, 2], null, [9000, 3]])
    expect(d).toEqual([[0, 1], [1000, 2], [5000, null], [9000, 3]])
    expect(toLineData([null, [1, 1], null])).toEqual([[1, 1]])
  })
  it('finds the nearest sample without interpolating across breaks', () => {
    const d = toLineData([[0, 1], [1000, 2], null, [9000, 3]])
    expect(nearestSample(d, 900, 500)).toEqual([1000, 2])
    expect(nearestSample(d, 5000, 500)).toBeNull()
    expect(nearestSample([], 0, 500)).toBeNull()
  })
  it('shades only the ranges without data', () => {
    const d = toLineData([[10_000, 1], [11_000, 2], null, [40_000, 3], null, [42_000, 3], [50_000, 4]])
    // from the start of the chart, the 29 s hole, not the 2 s one, and up to its end
    expect(gapsOf(d, [0, 60_000])).toEqual([[0, 10_000], [11_000, 40_000], [50_000, 60_000]])
    expect(gapsOf(toLineData([[0, 1], [60_000, 2]]), [0, 60_000])).toEqual([]) // slow item, no break
    expect(commonRanges([[[0, 10], [20, 40]], [[5, 25], [30, 50]]])).toEqual([[5, 10], [20, 25], [30, 40]])
    const series = [mk('A', 'rpm', [[0, 1], null, [60_000, 2]]), mk('B', 'rpm', [[0, 1], [30_000, 1], null, [60_000, 2]])]
    const areas = (layout: 'overlay' | 'stack') => (buildChart({ series, layout, tz: 'Asia/Tokyo', dark: false, compact: false }).option.series as { markArea?: { data: unknown } }[]).map((x) => x.markArea?.data)
    expect(areas('stack')).toEqual([[[{ xAxis: 0 }, { xAxis: 60_000 }]], [[{ xAxis: 30_000 }, { xAxis: 60_000 }]]])
    expect(areas('overlay')).toEqual([[[{ xAxis: 30_000 }, { xAxis: 60_000 }]], undefined])
  })
  it('overlays one y axis per unit and falls back to stack above the limit', () => {
    expect(effectiveLayout('overlay', 4)).toBe('overlay')
    expect(effectiveLayout('overlay', 5)).toBe('stack')
    const series = [mk('P8', 'rpm', [[0, 1], [1000, 2]]), mk('P25', 'kPa', [[0, 1], [1000, 2]]), mk('P25', 'psi', []), mk('P13', 'rpm', [[0, 5], [1000, 6]])]
    const o = buildChart({ series, layout: 'overlay', tz: 'Asia/Tokyo', dark: false, compact: false })
    expect(o.layout).toBe('overlay')
    expect(o.plotted.length).toBe(3)
    expect((o.option.yAxis as unknown[]).length).toBe(2)
    expect((o.option.series as { connectNulls: boolean }[]).every((s) => s.connectNulls === false)).toBe(true)
    expect(o.extent).toEqual([0, 1000])
    const s = buildChart({ series, layout: 'stack', tz: 'Asia/Tokyo', dark: true, compact: true })
    expect((s.option.grid as unknown[]).length).toBe(3)
  })
})

describe('track', () => {
  const segA: TrackPoint[] = [[35, 138, 0, 10], [35.001, 138, 1000, 20]]
  const segB: TrackPoint[] = [[35.01, 138, 60000, null], [35.011, 138, 61000, 5]]
  it('breaks the speed line between segments', () => {
    const s = speedSeries([segA, segB])
    expect(s.map((p) => p[1])).toEqual([36, 72, null, null, 18])
  })
  it('finds points by time only near real fixes', () => {
    const trips = [{ track: { segments: [segA, segB] } as never }]
    expect(nearestByTime(trips, 900)?.point).toBe(segA[1])
    expect(nearestByTime(trips, 30000)).toBeNull()
    expect(nearestByPosition(segB, 35.0109, 138)).toBe(segB[1])
  })
})
