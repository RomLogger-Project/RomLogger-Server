<script setup lang="ts">
// GNSS speed over time for the trips of the day. Hovering reports the time under the
// cursor so the map can show the nearest track point (time cursor link).
import { tx } from '@/shared/i18n'
import { CHART_FONT } from '@/shared/charts/font'
import { computed, ref } from 'vue'
import { useTheme } from 'vuetify'
import type { EChartsOption } from 'echarts'
import type { Trip } from '@/shared/api'
import { VChart } from '@/shared/charts/echarts'
import { kmh, nearestByTime, speedSeries, tripColor } from '@/features/trips/track'
import { fmtNum, fmtTime } from '@/shared/time'

const props = defineProps<{ trips: Trip[]; tz: string }>()
const emit = defineEmits<{ hover: [t: number | null] }>()
const theme = useTheme()
const chart = ref<InstanceType<typeof VChart> | null>(null)

const option = computed<EChartsOption>(() => {
  const dark = theme.current.value.dark
  const fg = dark ? '#c9d1d9' : '#3b4252', line = dark ? '#57575f' : '#c5cbd3'
  return {
    backgroundColor: 'transparent', animation: false, textStyle: { color: fg, fontFamily: CHART_FONT },
    grid: { left: 44, right: 14, top: 26, bottom: 26 },
    tooltip: {
      trigger: 'axis', confine: true, transitionDuration: 0, axisPointer: { type: 'line', snap: false },
      backgroundColor: dark ? '#19191c' : '#fff', borderColor: line, textStyle: { color: fg, fontSize: 12 },
      // Looked up by time so that nothing is shown between runs / in GNSS gaps.
      formatter: (params: unknown) => {
        const p = (Array.isArray(params) ? params[0] : params) as { axisValue?: number | string } | undefined
        const hit = nearestByTime(props.trips, Number(p?.axisValue))
        if (!hit) return tx('trips.noPosition')
        return `${fmtTime(hit.point[2], props.tz)}　${hit.point[3] === null ? tx('trips.noSpeed') : fmtNum(kmh(hit.point[3]), 1) + ' km/h'}`
      },
    },
    xAxis: {
      type: 'time', axisLine: { lineStyle: { color: line } }, splitLine: { show: false },
      axisLabel: { color: fg, fontSize: 10, hideOverlap: true, formatter: (v: number) => fmtTime(v, props.tz).slice(0, 5) },
    },
    yAxis: {
      type: 'value', name: 'km/h', min: 0, nameTextStyle: { color: fg, fontSize: 10 }, axisLabel: { color: fg, fontSize: 10 },
      splitLine: { lineStyle: { color: dark ? '#323238' : '#e6e9ed' } },
    },
    dataZoom: [{ type: 'inside', filterMode: 'none' }],
    series: props.trips.flatMap((t, i) => (t.track ? [{
      type: 'line' as const, showSymbol: false, connectNulls: false, data: speedSeries(t.track.segments),
      lineStyle: { width: 1.3, color: tripColor(i) }, itemStyle: { color: tripColor(i) },
    }] : [])),
  }
})

function onMove(e: { offsetX: number; offsetY: number }) {
  const c = chart.value
  if (!c) return
  const px = [e.offsetX, e.offsetY]
  if (!c.containPixel({ gridIndex: 0 }, px)) { emit('hover', null); return }
  const v = c.convertFromPixel({ gridIndex: 0 }, px) as number[]
  emit('hover', Number.isFinite(v?.[0]) ? v[0] : null)
}
</script>

<template>
  <div data-test="trip-speed-chart" style="height: 180px; width: 100%">
    <VChart ref="chart" :option="option" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%"
            @zr:mousemove="onMove" @zr:globalout="emit('hover', null)" />
  </div>
</template>
