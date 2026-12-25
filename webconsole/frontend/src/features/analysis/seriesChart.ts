// Builds the ECharts option of the analysis chart from a SeriesResponse.
// Pure (no DOM) so it can be unit-tested. Rules: nulls stay breaks, units are never
// converted or merged, times are formatted in the display TZ (ECharts would use the browser TZ).
import { tx } from '@/shared/i18n'
import { CHART_FONT } from '@/shared/charts/font'
import { store } from '@/shared/store'
import type { EChartsOption } from 'echarts'
import type { Series } from '@/shared/api'
import { fmtDateTime, fmtNum, fmtTime } from '@/shared/time'

export const SERIES_COLORS = ['#1f6feb', '#e36209', '#1a7f37', '#8250df', '#d1242f', '#0a7ea4', '#bf3989', '#9a6700']
export type Layout = 'overlay' | 'stack'
export const MAX_OVERLAY_UNITS = 4

export const seriesKey = (s: Pick<Series, 'parameter_id' | 'unit'>) => `${s.parameter_id}|${s.unit ?? ''}`
export const seriesLabel = (s: Pick<Series, 'parameter_id' | 'name' | 'unit'>) =>
  `${s.name ?? s.parameter_id} (${s.parameter_id})${s.unit ? ` [${s.unit}]` : ''}`

/** [t, v] points; a null break becomes [midpoint, null] so the line is cut there. */
export function toLineData(points: Series['points']): [number, number | null][] {
  const out: [number, number | null][] = []
  for (let i = 0; i < points.length; i++) {
    const p = points[i]
    if (p) { out.push(p); continue }
    const prev = out[out.length - 1], next = points.slice(i + 1).find(Boolean)
    if (prev && next) out.push([(prev[0] + next[0]) / 2, null])
  }
  return out
}

/** Shorter holes (a segment change while recording) are left as a break in the line. */
const MIN_GAP_MS = 5000

/** Ranges of the chart without data: at the null breaks, and before the first / after the last sample. */
export function gapsOf(data: [number, number | null][], [lo, hi]: [number, number]): [number, number][] {
  const out: [number, number][] = []
  let from = lo, broken = true
  for (const [t, v] of data) {
    if (v === null) { broken = true; continue }
    if (broken && t - from > MIN_GAP_MS) out.push([from, t])
    from = t; broken = false
  }
  if (hi - from > MIN_GAP_MS) out.push([from, hi])
  return out
}

/** Ranges contained in every list: with overlaid series, only where none of them has data. */
export function commonRanges(lists: [number, number][][]): [number, number][] {
  if (!lists.length) return []
  return lists.reduce((a, b) => {
    const out: [number, number][] = []
    for (let i = 0, j = 0; i < a.length && j < b.length;) {
      const from = Math.max(a[i][0], b[j][0]), to = Math.min(a[i][1], b[j][1])
      if (from < to) out.push([from, to])
      if (a[i][1] < b[j][1]) i++; else j++
    }
    return out
  })
}

/** Value of the sample nearest to t, or null when none within tolMs (never interpolated). */
export function nearestSample(data: [number, number | null][], t: number, tolMs: number): [number, number] | null {
  if (!data.length) return null
  let lo = 0, hi = data.length - 1
  while (lo < hi) { const mid = (lo + hi) >> 1; if (data[mid][0] < t) lo = mid + 1; else hi = mid }
  let best: [number, number] | null = null
  for (const i of [lo - 1, lo]) {
    const p = data[i]
    if (!p || p[1] === null) continue
    const d = Math.abs(p[0] - t)
    if (d <= tolMs && (!best || d < Math.abs(best[0] - t))) best = [p[0], p[1]]
  }
  return best
}

export function effectiveLayout(wanted: Layout, unitCount: number, maxOverlayUnits = MAX_OVERLAY_UNITS): Layout {
  return wanted === 'overlay' && unitCount <= maxOverlayUnits ? 'overlay' : 'stack'
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)

export interface ChartInput {
  series: Series[]; layout: Layout; tz: string; dark: boolean; compact: boolean
}
export interface ChartBuild { option: EChartsOption; height: number; plotted: Series[]; layout: Layout; extent: [number, number] | null }

export function buildChart(inp: ChartInput): ChartBuild {
  const plotted = inp.series.filter((s) => s.points.some(Boolean))
  const colorOf = (s: Series) => SERIES_COLORS[inp.series.indexOf(s) % SERIES_COLORS.length]
  const data = plotted.map((s) => toLineData(s.points))
  const units = [...new Set(plotted.map((s) => s.unit ?? ''))]
  const layout = effectiveLayout(inp.layout, units.length, inp.compact ? 2 : MAX_OVERLAY_UNITS)

  let lo = Infinity, hi = -Infinity
  for (const d of data) if (d.length) { lo = Math.min(lo, d[0][0]); hi = Math.max(hi, d[d.length - 1][0]) }
  const extent: [number, number] | null = lo < hi ? [lo, hi] : null

  const fg = inp.dark ? '#c9d1d9' : '#3b4252'
  const line = inp.dark ? '#57575f' : '#c5cbd3'
  const split = inp.dark ? '#323238' : '#e6e9ed'
  const span = extent ? extent[1] - extent[0] : 0
  const tick = (v: number) => (span > 36 * 3600_000 ? fmtDateTime(v, inp.tz, false).slice(5) : fmtTime(v, inp.tz))
  // Never show a sample from across a break: same limit as the server's series_break_seconds.
  // Downsampled series keep 2 samples per bucket, so allow about one bucket width there.
  const tolOf = (x: Series) => (x.downsampled ? Math.max(5000, span / 1000) : 5000)

  const gaps = extent ? data.map((d) => gapsOf(d, extent)) : []
  const shade = (ranges: [number, number][]) => ({
    silent: true, animation: false, itemStyle: { color: inp.dark ? 'rgba(255,255,255,0.10)' : 'rgba(60,66,76,0.14)' },
    data: ranges.map(([a, b]): [{ xAxis: number }, { xAxis: number }] => [{ xAxis: a }, { xAxis: b }]),
  })

  const base = {
    type: 'line' as const, showSymbol: false, connectNulls: false, animation: false,
    lineStyle: { width: 1.3 }, emphasis: { disabled: true },
  }
  const axisW = inp.compact ? 46 : 60
  const yLabel = { color: fg, fontSize: 10, formatter: (v: number) => (Math.abs(v) >= 10000 ? `${fmtNum(v / 1000, 1)}k` : fmtNum(v, 2)) }

  const option: EChartsOption = {
    backgroundColor: 'transparent', animation: false, color: SERIES_COLORS,
    textStyle: { color: fg, fontFamily: CHART_FONT },
    tooltip: {
      trigger: 'axis', confine: true, transitionDuration: 0,
      axisPointer: { type: 'line', snap: false, lineStyle: { color: inp.dark ? '#8b949e' : '#57606a' } },
      backgroundColor: inp.dark ? '#19191c' : '#ffffff', borderColor: line, textStyle: { color: fg, fontSize: 12 },
      // ECharts lists only the series nearest to the cursor when sample times differ,
      // so every series is looked up here by time instead.
      formatter: (params: unknown) => {
        const first = (Array.isArray(params) ? params[0] : params) as { axisValue?: number | string } | undefined
        const t = Number(first?.axisValue)
        if (!Number.isFinite(t)) return ''
        const rows = plotted.map((s, i) => {
          const hit = nearestSample(data[i], t, tolOf(s))
          return `<div style="display:flex;gap:8px;justify-content:space-between"><span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${colorOf(s)};margin-right:4px"></span>${esc(s.name ?? s.parameter_id)}</span><b>${hit ? fmtNum(hit[1], 3) : '—'} ${esc(s.unit ?? '')}</b>${hit && Math.abs(hit[0] - t) >= 1000 ? `<span style="opacity:.7"> @${fmtTime(hit[0], inp.tz)}</span>` : ''}</div>`
        })
        return `<div style="min-width:180px"><div style="margin-bottom:2px">${fmtDateTime(t, inp.tz)}.${String(Math.floor(t % 1000)).padStart(3, '0')}</div>${rows.join('')}</div>`
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false } },
  }
  const xBase = {
    type: 'time' as const, min: extent?.[0], max: extent?.[1],
    axisLine: { lineStyle: { color: line } }, splitLine: { show: false },
    axisLabel: { color: fg, fontSize: 10, hideOverlap: true, formatter: (v: number) => tick(v) },
  }
  const sliderH = 26, bottomPad = 16 + sliderH + 28
  let height: number

  if (layout === 'overlay') {
    const nL = Math.ceil(units.length / 2), nR = Math.floor(units.length / 2)
    height = inp.compact ? 380 : 480
    option.legend = { type: 'scroll', top: 0, textStyle: { color: fg, fontSize: 11 }, pageTextStyle: { color: fg }, pageIconColor: fg }
    option.grid = [{ left: 8 + Math.max(1, nL) * axisW, right: 12 + nR * axisW, top: 58, bottom: bottomPad }]
    option.xAxis = [{ ...xBase }]
    option.yAxis = units.map((u, i) => {
      const own = plotted.filter((s) => (s.unit ?? '') === u)
      const c = own.length === 1 ? colorOf(own[0]) : fg
      return {
        type: 'value' as const, scale: true, name: u || tx('analysis.noUnit2'), position: i % 2 ? 'right' as const : 'left' as const, offset: Math.floor(i / 2) * axisW,
        nameTextStyle: { color: c, fontSize: 11 }, axisLine: { show: true, lineStyle: { color: c } },
        axisLabel: yLabel, splitLine: { show: i === 0, lineStyle: { color: split } },
      }
    })
    option.series = plotted.map((s, i) => ({
      ...base, name: seriesLabel(s), data: data[i], yAxisIndex: units.indexOf(s.unit ?? ''),
      itemStyle: { color: colorOf(s) }, lineStyle: { ...base.lineStyle, color: colorOf(s) },
      ...(i === 0 ? { markArea: shade(commonRanges(gaps)) } : {}),
    }))
  } else {
    const gh = inp.compact ? 110 : 130, gap = 42, top0 = 32
    const n = Math.max(1, plotted.length)
    height = top0 + n * gh + (n - 1) * gap + bottomPad
    const top = (i: number) => top0 + i * (gh + gap)
    option.title = plotted.map((s, i) => ({
      text: seriesLabel(s), left: 8, top: top(i) - 27, textStyle: { color: colorOf(s), fontSize: 12, fontWeight: 'normal' as const },
    }))
    option.grid = plotted.map((_, i) => ({ left: 8 + axisW, right: 16, top: top(i), height: gh }))
    option.xAxis = plotted.map((_, i) => ({
      ...xBase, gridIndex: i, axisLabel: { ...xBase.axisLabel, show: i === plotted.length - 1 }, axisTick: { show: i === plotted.length - 1 },
    }))
    option.yAxis = plotted.map((_, i) => ({
      type: 'value' as const, scale: true, gridIndex: i, splitNumber: 3,
      axisLine: { show: true, lineStyle: { color: line } }, axisLabel: yLabel, splitLine: { lineStyle: { color: split } },
    }))
    option.series = plotted.map((s, i) => ({
      ...base, name: seriesLabel(s), data: data[i], xAxisIndex: i, yAxisIndex: i,
      itemStyle: { color: colorOf(s) }, lineStyle: { ...base.lineStyle, color: colorOf(s) },
      markArea: shade(gaps[i] ?? []),
    }))
  }
  const allX = (option.xAxis as unknown[]).map((_, i) => i)
  option.dataZoom = [
    { type: 'inside', xAxisIndex: allX, filterMode: 'none' },
    {
      type: 'slider', xAxisIndex: allX, filterMode: 'none', height: sliderH, bottom: 10, showDataShadow: false, brushSelect: false,
      textStyle: { color: fg, fontSize: 10 }, borderColor: line, labelFormatter: (v: number) => tick(v),
    },
  ]
  return { option, height, plotted, layout, extent }
}
