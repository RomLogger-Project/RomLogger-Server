// Pure ECharts option builders for the distribution view (histogram, scatter).
// Rules: bins are shared by all targets of one unit (server decides the edges), counts
// are raw values only, scatter points are real sample pairs (never interpolated).
import { tx } from '@/shared/i18n'
import { CHART_FONT } from '@/shared/charts/font'
import type { EChartsOption } from 'echarts'
import type { HistogramGroup, PairCell, Axis, TargetInfo } from './analysisApi'
import { TARGET_COLORS } from './targets'
import { fmtNum } from '@/shared/time'

export type HistMode = 'count' | 'ratio'

const colors = (dark: boolean) => ({ fg: dark ? '#c9d1d9' : '#3b4252', line: dark ? '#57575f' : '#c5cbd3', split: dark ? '#323238' : '#e6e9ed' })

/** Bin centres and labels for edges. */
export function binCentres(edges: number[]): number[] {
  return edges.slice(0, -1).map((e, i) => (e + edges[i + 1]) / 2)
}

/** count -> share of that target's values (each target sums to 1, so different lengths compare). */
export function normalise(counts: number[], mode: HistMode): number[] {
  if (mode === 'count') return counts
  const total = counts.reduce((a, b) => a + b, 0)
  return total ? counts.map((c) => c / total) : counts
}

export function buildHistogram(g: HistogramGroup, targets: TargetInfo[], mode: HistMode, dark: boolean): EChartsOption {
  const c = colors(dark)
  const centres = binCentres(g.edges)
  const w = g.edges.length > 1 ? g.edges[1] - g.edges[0] : 1
  const digits = w >= 10 ? 0 : w >= 1 ? 1 : w >= 0.1 ? 2 : 3
  const cats = centres.map((_, i) => `${fmtNum(g.edges[i], digits)}–${fmtNum(g.edges[i + 1], digits)}`)
  const label = (key: string) => targets.find((t) => t.key === key)?.label ?? key
  return {
    backgroundColor: 'transparent', animation: false, textStyle: { color: c.fg, fontFamily: CHART_FONT },
    legend: { top: 0, textStyle: { color: c.fg, fontSize: 11 } },
    tooltip: { trigger: 'axis', confine: true, axisPointer: { type: 'shadow' }, valueFormatter: (v) => (mode === 'ratio' ? `${fmtNum(Number(v) * 100, 1)}%` : fmtNum(Number(v), 0)) },
    grid: { left: 56, right: 16, top: 36, bottom: 56 },
    xAxis: { type: 'category', data: cats, name: g.unit ?? '', nameLocation: 'middle', nameGap: 40, axisLabel: { color: c.fg, fontSize: 10, hideOverlap: true }, axisLine: { lineStyle: { color: c.line } } },
    yAxis: { type: 'value', name: mode === 'ratio' ? tx('analysis.share') : tx('common.count'), axisLabel: { color: c.fg, fontSize: 10, formatter: (v: number) => (mode === 'ratio' ? `${fmtNum(v * 100, 0)}%` : fmtNum(v, 0)) }, splitLine: { lineStyle: { color: c.split } } },
    series: g.by_target.map((t, i) => ({
      type: 'bar' as const, name: label(t.target), data: t.counts.length ? normalise(t.counts, mode) : [],
      itemStyle: { color: TARGET_COLORS[targets.findIndex((x) => x.key === t.target) % TARGET_COLORS.length] },
      barGap: '0%', barCategoryGap: g.by_target.length > 1 ? '10%' : '2%', large: false, z: i,
    })),
  }
}

const esc = (s: string) => s.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`)
export const axisLabel = (a: Axis) => `${a.name ?? a.parameter_id} (${a.parameter_id})${a.unit ? ` [${a.unit}]` : ''}`

export function buildScatter(x: Axis, y: Axis, cells: PairCell[], targets: TargetInfo[], dark: boolean): EChartsOption {
  const c = colors(dark)
  const label = (key: string) => targets.find((t) => t.key === key)?.label ?? key
  return {
    backgroundColor: 'transparent', animation: false, textStyle: { color: c.fg, fontFamily: CHART_FONT },
    legend: { top: 0, textStyle: { color: c.fg, fontSize: 11 } },
    tooltip: {
      trigger: 'item', confine: true,
      formatter: (p: unknown) => {
        const d = (p as { value: [number, number, number]; seriesName: string })
        return tx('analysis.timeDifferenceMs', { target: esc(d.seriesName), xName: esc(x.name ?? x.parameter_id), xValue: fmtNum(d.value[0], 3), xUnit: esc(x.unit ?? ''), yName: esc(y.name ?? y.parameter_id), yValue: fmtNum(d.value[1], 3), yUnit: esc(y.unit ?? ''), ms: fmtNum(d.value[2], 0) })
      },
    },
    grid: { left: 64, right: 24, top: 36, bottom: 52 },
    xAxis: { type: 'value', scale: true, name: axisLabel(x), nameLocation: 'middle', nameGap: 30, axisLabel: { color: c.fg, fontSize: 10 }, axisLine: { lineStyle: { color: c.line } }, splitLine: { lineStyle: { color: c.split } } },
    yAxis: { type: 'value', scale: true, name: axisLabel(y), nameTextStyle: { align: 'left' }, axisLabel: { color: c.fg, fontSize: 10 }, splitLine: { lineStyle: { color: c.split } } },
    series: cells.filter((t) => t.points.length).map((t) => ({
      type: 'scatter' as const, name: label(t.target), data: t.points, symbolSize: 3, large: t.points.length > 2000,
      itemStyle: { color: TARGET_COLORS[targets.findIndex((k) => k.key === t.target) % TARGET_COLORS.length], opacity: 0.55 },
    })),
  }
}
