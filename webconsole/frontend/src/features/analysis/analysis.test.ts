import { describe, expect, it } from 'vitest'
import { parseTargets, parseToken, joinTargets, MAX_TARGETS } from './targets'
import { deletePreset, loadPresets, PresetError, resolveUserPreset, savePreset, STORAGE_KEY, MAX_PRESETS, type Storage } from './userPresets'
import { binCentres, buildHistogram, buildScatter, normalise } from './distributionCharts'
import { buildOverlay, toElapsed } from './compareChart'
import { fmtSeconds, pct, streamFlags } from './quality'
import type { HistogramGroup, PairCell, QualityStream, TargetInfo } from './analysisApi'

const RUN = '6c47910e-1b1a-5d2e-a8a1-2584782b183c'
const mem = (): Storage & { data: Record<string, string> } => {
  const data: Record<string, string> = {}
  return { data, getItem: (k) => data[k] ?? null, setItem: (k, v) => { data[k] = v } }
}

describe('targets', () => {
  it('parses run/day/range tokens and rejects malformed ones', () => {
    expect(parseToken(`run:${RUN}`)?.kind).toBe('run')
    expect(parseToken('day:2026-12-10')?.value).toBe('2026-12-10')
    expect(parseToken('range:2026-12-10T00:00:00Z/2026-12-10T01:00:00Z')?.kind).toBe('range')
    for (const bad of ['run:xyz', 'day:12/10', 'week:2026-12-10', 'range:2026-12-10T01:00:00Z/2026-12-10T00:00:00Z', 'range:a/b/c']) {
      expect(parseToken(bad)).toBeNull()
    }
  })
  it('dedupes and caps at MAX_TARGETS', () => {
    const raw = ['day:2026-12-10', 'day:2026-12-10', 'day:2026-12-11', 'bogus', 'day:2026-12-12', 'day:2026-12-13', 'day:2026-12-14'].join(',')
    const ts = parseTargets(raw)
    expect(ts).toHaveLength(MAX_TARGETS)
    expect(joinTargets(ts)).toBe('day:2026-12-10,day:2026-12-11,day:2026-12-12,day:2026-12-13')
    expect(parseTargets(undefined)).toEqual([])
  })
})

describe('user presets (localStorage)', () => {
  it('saves, replaces by name, deletes', () => {
    const st = mem()
    let list = savePreset({ name: 'ブースト確認', parameter_ids: ['P8', 'P25', 'P8'] }, st)
    expect(list).toHaveLength(1)
    expect(list[0].parameter_ids).toEqual(['P8', 'P25'])
    list = savePreset({ name: 'ブースト確認', parameter_ids: ['P13'] }, st)
    expect(list).toHaveLength(1)
    expect(loadPresets(st)[0].parameter_ids).toEqual(['P13'])
    expect(deletePreset(list[0].id, st)).toEqual([])
  })
  it('stores UI choices only and validates input', () => {
    const st = mem()
    expect(() => savePreset({ name: ' ', parameter_ids: ['P8'] }, st)).toThrow(PresetError)
    expect(() => savePreset({ name: 'x', parameter_ids: [] }, st)).toThrow(PresetError)
    expect(() => savePreset({ name: 'x', parameter_ids: ['P8;DROP'] }, st)).toThrow(PresetError)
    savePreset({ name: '散布', parameter_ids: [], x: 'P8', y: 'P25', tolerance_ms: 100 }, st)
    const saved = JSON.parse(st.data[STORAGE_KEY])
    expect(Object.keys(saved[0]).sort()).toEqual(['created_at', 'id', 'name', 'parameter_ids', 'tolerance_ms', 'x', 'y'])
  })
  it('drops broken entries instead of guessing', () => {
    const st = mem()
    st.setItem(STORAGE_KEY, JSON.stringify([{ id: 'a', name: 'ok', parameter_ids: ['P8'], created_at: 'x' }, { id: 'b', name: 'bad', parameter_ids: ['<script>'] }, 42]))
    expect(loadPresets(st).map((p) => p.id)).toEqual(['a'])
    st.setItem(STORAGE_KEY, '{not json')
    expect(loadPresets(st)).toEqual([])
  })
  it('limits the count', () => {
    const st = mem()
    for (let i = 0; i < MAX_PRESETS; i++) savePreset({ name: `p${i}`, parameter_ids: ['P8'] }, st)
    expect(() => savePreset({ name: 'over', parameter_ids: ['P8'] }, st)).toThrow(PresetError)
  })
  it('resolves against available parameters without filling', () => {
    const r = resolveUserPreset({ id: '1', name: 'n', parameter_ids: ['P8', 'E9'], created_at: '' }, new Set(['P8']))
    expect(r).toEqual({ found: ['P8'], missing: ['E9'] })
  })
})

const targets: TargetInfo[] = [
  { key: 'run:a', kind: 'run', label: 'A', run_id: 'a', window: { from: '2026-12-10T00:00:00Z', to: '2026-12-10T00:30:00Z' } },
  { key: 'run:b', kind: 'run', label: 'B', run_id: 'b', window: null },
]

describe('distribution charts', () => {
  it('histogram uses shared edges and ratio per target', () => {
    expect(binCentres([0, 2, 4])).toEqual([1, 3])
    expect(normalise([1, 3], 'ratio')).toEqual([0.25, 0.75])
    expect(normalise([0, 0], 'ratio')).toEqual([0, 0])
    const g: HistogramGroup = { unit: 'rpm', name: 'Engine Speed', sensor_kind: 'ecu', edges: [0, 1000, 2000],
      by_target: [{ target: 'run:a', counts: [3, 1], stats: null, missing_reason: null }, { target: 'run:b', counts: [], stats: null, missing_reason: 'no_values_in_range' }] }
    const opt = buildHistogram(g, targets, 'count', false) as { series: { data: number[]; name: string }[]; xAxis: { data: string[] } }
    expect(opt.xAxis.data).toHaveLength(2)
    expect(opt.series[0].data).toEqual([3, 1])
    expect(opt.series[1].data).toEqual([])           // no bars invented for a target without values
  })
  it('scatter plots only real pairs, one series per target with points', () => {
    const cell = (target: string, points: [number, number, number][]): PairCell => ({ target, points, sampled: false, stride: 1, missing_reason: null,
      x_count: 1, y_count: 1, paired: points.length, unpaired_x: 0, y_used: 1, y_reused: 0, dt_abs_ms: null })
    const ax = { parameter_id: 'P8', name: 'Engine Speed', unit: 'rpm', sensor_kind: 'ecu' }
    const opt = buildScatter(ax, { ...ax, parameter_id: 'P25', unit: 'kPa' }, [cell('run:a', [[1, 2, 0]]), cell('run:b', [])], targets, true) as { series: { data: unknown[] }[] }
    expect(opt.series).toHaveLength(1)
    expect(opt.series[0].data).toEqual([[1, 2, 0]])
  })
})

describe('elapsed overlay', () => {
  it('shifts by the target start and keeps breaks', () => {
    const start = Date.parse('2026-12-10T00:00:00Z')
    expect(toElapsed([[start, 1], null, [start + 10_000, 2]], start)).toEqual([[0, 1], [5, null], [10, 2]])
    const s = { parameter_id: 'P8', name: 'n', unit: 'rpm', sensor_kind: 'ecu', data: 'real' as const, raw_count: 1, downsampled: false, points: [[start, 1]] as [number, number][], stats: null, missing_reason: null }
    const opt = buildOverlay('t', 'rpm', [{ label: 'A', startMs: start, series: s }, { label: 'B', startMs: 0, series: null }], false) as { series: unknown[] }
    expect(opt.series).toHaveLength(1)
  })
})

describe('quality helpers', () => {
  it('formats and flags facts only', () => {
    expect(pct(0.966)).toBe('96.6%')
    expect(pct(null)).toBe('—')
    expect(fmtSeconds(0.25)).toBe('250 ms')
    expect(fmtSeconds(61)).toBe('61 s')
    expect(fmtSeconds(7200)).toBe('2 時間')
    const s: QualityStream = { sensor_kind: 'gnss', observations: 10, runs: 1, segments: 1, first: null, last: null,
      period_s: { median: 1, p95: 1, max: 61 }, rate_hz: 1, intervals: 9, same_time_intervals: 0, gap_threshold_s: 3,
      gap_intervals: 1, gap_seconds: 61, continuity: 0.9, coverage: 0.9,
      delay_s: { median: 1, p95: 2, max: 7200, min: -1, negative: 2, count: 10 } }
    const texts = streamFlags(s).map((f) => f.text).join(' ')
    expect(texts).toContain('途切れ 1 回')
    expect(texts).toContain('端末時計のずれ')
    expect(texts).toContain('遅れて受信')
    expect(texts).not.toMatch(/故障|異常|危険/)
  })
})
