// Overlay of the same parameter from several targets on an elapsed-time axis
// (seconds from each target's start). Pure; breaks (null) are kept, nothing is
// resampled or aligned beyond shifting each target by its own start time.
import { tx } from '@/shared/i18n'
import { CHART_FONT } from '@/shared/charts/font'
import type { EChartsOption } from 'echarts'
import type { Series } from '@/shared/api'
import { TARGET_COLORS } from './targets'
import { toLineData } from './seriesChart'
import { fmtDuration, fmtNum } from '@/shared/time'

export interface OverlayInput { label: string; color?: string; startMs: number; series: Series | null }

/** [elapsed_s, value|null] from [epoch_ms, value] points, keeping breaks. */
export function toElapsed(points: Series['points'], startMs: number): [number, number | null][] {
  return toLineData(points).map(([t, v]) => [(t - startMs) / 1000, v])
}

export function buildOverlay(title: string, unit: string | null, inputs: OverlayInput[], dark: boolean): EChartsOption {
  const fg = dark ? '#c9d1d9' : '#3b4252', split = dark ? '#323238' : '#e6e9ed', line = dark ? '#57575f' : '#c5cbd3'
  return {
    backgroundColor: 'transparent', animation: false, textStyle: { color: fg, fontFamily: CHART_FONT },
    title: { text: title, left: 8, top: 0, textStyle: { color: fg, fontSize: 12, fontWeight: 'normal' } },
    legend: { top: 0, right: 8, textStyle: { color: fg, fontSize: 11 } },
    tooltip: { trigger: 'axis', confine: true, axisPointer: { snap: false }, valueFormatter: (v) => (v === null || v === undefined ? '—' : `${fmtNum(Number(v), 3)} ${unit ?? ''}`) },
    grid: { left: 60, right: 16, top: 30, bottom: 40 },
    xAxis: { type: 'value', min: 0, name: tx('analysis.elapsedTime'), nameLocation: 'middle', nameGap: 26, axisLabel: { color: fg, fontSize: 10, formatter: (v: number) => fmtDuration(v) }, axisLine: { lineStyle: { color: line } }, splitLine: { show: false } },
    yAxis: { type: 'value', scale: true, name: unit ?? '', axisLabel: { color: fg, fontSize: 10 }, splitLine: { lineStyle: { color: split } } },
    dataZoom: [{ type: 'inside', filterMode: 'none' }],
    series: inputs.filter((i) => i.series?.points.some(Boolean)).map((i, k) => ({
      type: 'line' as const, name: i.label, showSymbol: false, connectNulls: false, animation: false,
      data: toElapsed(i.series!.points, i.startMs), lineStyle: { width: 1.2, color: i.color ?? TARGET_COLORS[k % TARGET_COLORS.length] },
      itemStyle: { color: i.color ?? TARGET_COLORS[k % TARGET_COLORS.length] },
    })),
  }
}
