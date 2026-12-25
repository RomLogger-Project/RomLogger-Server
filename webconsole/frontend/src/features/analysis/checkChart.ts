// Charts of the check view: one panel per parameter, the usual range as a grey band and the
// parts outside it in red. Pure (no DOM), like seriesChart.ts.
import { CHART_FONT } from '@/shared/charts/font'
import type { EChartsOption } from 'echarts'
import type { Series } from '@/shared/api'
import { fmtDateTime, fmtNum, fmtTime } from '@/shared/time'
import type { Limit } from './analysisApi'
import { unitText } from './checkText'
import { nearestSample, toLineData } from './seriesChart'

type Point = [number, number | null]
/** ranges: only values inside these times count as outside (a check that applies at full throttle). */
export interface PanelLimit { limit: Limit; ranges?: [number, number][] }
export interface CheckChartInput {
  series: Series[]; limits: Record<string, PanelLimit>; names: Record<string, string>
  bands?: [number, number][]; window?: [number, number]; tz: string; dark: boolean; compact: boolean
}

/** The line drawn in red: samples outside the limit, broken where the values are inside. */
export function outsideData(data: Point[], { limit, ranges }: PanelLimit): Point[] {
  return data.map(([t, v]) => {
    const out = v !== null && ((limit.min !== null && v < limit.min) || (limit.max !== null && v > limit.max))
    return [t, out && (!ranges || ranges.some(([a, b]) => t >= a && t <= b)) ? v : null]
  })
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)

export function buildCheckChart(inp: CheckChartInput): { option: EChartsOption; height: number } {
  const own = inp.series.filter((s) => s.points.some(Boolean))
  const data = own.map((s) => toLineData(s.points))
  const c = inp.dark
    ? { fg: '#c9d1d9', axis: '#57575f', split: '#323238', line: '#6ea8fe', out: '#ff6b5e', usual: 'rgba(255,255,255,0.11)', band: 'rgba(255,107,94,0.20)' }
    : { fg: '#3b4252', axis: '#c5cbd3', split: '#e6e9ed', line: '#1f6feb', out: '#d1242f', usual: 'rgba(60,66,76,0.13)', band: 'rgba(209,36,47,0.14)' }
  const times = data.flatMap((d) => (d.length ? [d[0][0], d[d.length - 1][0]] : []))
  const [min, max] = inp.window ?? [Math.min(...times), Math.max(...times)]
  const tol = Math.max(5000, (max - min) / 1000)
  const title = (s: Series) => `${inp.names[s.parameter_id] ?? s.name ?? s.parameter_id}${unitText(s.unit) ? ` [${unitText(s.unit)}]` : ''}`

  const ph = inp.compact ? 76 : 84, gap = 34, top0 = 26
  const top = (i: number) => top0 + i * (ph + gap)
  const n = Math.max(1, own.length)
  const option: EChartsOption = {
    textStyle: { fontFamily: CHART_FONT }, animation: false,
    title: own.map((s, i) => ({ text: title(s), left: 4, top: top(i) - 24, textStyle: { color: c.fg, fontSize: 12, fontWeight: 'normal' as const } })),
    grid: own.map((_, i) => ({ left: 48, right: 12, top: top(i), height: ph })),
    xAxis: own.map((_, i) => ({
      type: 'time' as const, gridIndex: i, min, max, axisLine: { onZero: false, lineStyle: { color: c.axis } }, splitLine: { show: false },
      axisTick: { show: i === own.length - 1 },
      axisLabel: { show: i === own.length - 1, color: c.fg, fontSize: 10, hideOverlap: true, formatter: (v: number) => fmtTime(v, inp.tz) },
    })),
    yAxis: own.map((s, i) => {
      const l = inp.limits[s.parameter_id]?.limit
      return {
        type: 'value' as const, gridIndex: i, scale: true, splitNumber: 2, axisLine: { show: false },
        // The limit stays in view, so that the distance to it can be seen.
        min: l?.min == null ? undefined : (v: { min: number }) => Math.min(v.min, l.min!),
        max: l?.max == null ? (l?.min == null ? undefined : (v: { max: number }) => Math.max(v.max, l.min!)) : (v: { max: number }) => Math.max(v.max, l.max!),
        axisLabel: { color: c.fg, fontSize: 10, formatter: (v: number) => fmtNum(v, 2) }, splitLine: { lineStyle: { color: c.split } },
      }
    }),
    series: own.flatMap((s, i) => {
      const l = inp.limits[s.parameter_id]
      const base = { type: 'line' as const, xAxisIndex: i, yAxisIndex: i, connectNulls: false, animation: false, silent: true, emphasis: { disabled: true } }
      const areas = [
        ...(l ? [[{ yAxis: l.limit.min ?? 'min', itemStyle: { color: c.usual } }, { yAxis: l.limit.max ?? 'max' }]] : []),
        ...(inp.bands ?? []).map(([a, b]) => [{ xAxis: a, itemStyle: { color: c.band } }, { xAxis: b }]),
      ]
      return [
        { ...base, data: data[i], showSymbol: false, itemStyle: { color: c.line }, lineStyle: { width: 1.4, color: c.line },
          ...(areas.length ? { markArea: { silent: true, animation: false, data: areas as never } } : {}) },
        ...(l ? [{ ...base, data: outsideData(data[i], l), z: 3, showSymbol: true, symbol: 'circle', symbolSize: 4, itemStyle: { color: c.out }, lineStyle: { width: 2.6, color: c.out } }] : []),
      ]
    }),
    tooltip: {
      trigger: 'axis', confine: true, backgroundColor: inp.dark ? '#242428' : '#ffffff', borderColor: c.axis, textStyle: { color: c.fg, fontSize: 12 },
      formatter: (params: unknown) => {
        const first = (Array.isArray(params) ? params[0] : params) as { axisValue?: number | string } | undefined
        const t = Number(first?.axisValue)
        if (!Number.isFinite(t)) return ''
        const rows = own.map((s, i) => {
          const hit = nearestSample(data[i], t, tol)
          return `<div style="display:flex;gap:12px;justify-content:space-between"><span>${esc(title(s))}</span><b>${hit ? fmtNum(hit[1], 3) : '—'}</b></div>`
        })
        return `<div style="margin-bottom:2px">${fmtDateTime(t, inp.tz)}</div>${rows.join('')}`
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false } },
  }
  return { option, height: top0 + n * ph + (n - 1) * gap + 26 }
}
