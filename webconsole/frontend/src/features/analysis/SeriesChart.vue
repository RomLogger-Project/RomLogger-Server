<script setup lang="ts">
// Analysis time-series chart. The option is built in lib/b/seriesChart.ts; this component
// only renders it and reports the zoomed time range.
import { computed, watch } from 'vue'
import { useDisplay, useTheme } from 'vuetify'
import type { Marker, Series } from '@/shared/api'
import { VChart } from '@/shared/charts/echarts'
import { buildChart, type Layout } from '@/features/analysis/seriesChart'

const props = defineProps<{ series: Series[]; markers: Marker[]; layout: Layout; tz: string }>()
const emit = defineEmits<{ zoom: [range: [number, number] | null]; layout: [effective: Layout] }>()

const theme = useTheme()
const { smAndDown } = useDisplay()
const built = computed(() => buildChart({
  series: props.series, markers: props.markers, layout: props.layout, tz: props.tz, dark: theme.current.value.dark, compact: smAndDown.value,
}))
// A rebuilt chart starts unzoomed.
watch(built, (b) => { emit('layout', b.layout); emit('zoom', null) }, { immediate: true })

interface ZoomEvent { start?: number; end?: number; batch?: { start?: number; end?: number }[] }
function onZoom(payload: unknown) {
  const e = payload as ZoomEvent
  const z = e.batch?.[0] ?? e
  const ext = built.value.extent
  if (!ext || z.start === undefined || z.end === undefined) return
  if (z.start <= 0.01 && z.end >= 99.99) { emit('zoom', null); return }
  const w = ext[1] - ext[0]
  emit('zoom', [ext[0] + (w * z.start) / 100, ext[0] + (w * z.end) / 100])
}
</script>

<template>
  <div data-test="analysis-chart" :style="{ height: built.height + 'px', width: '100%' }">
    <VChart :option="built.option" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%" @datazoom="onZoom" />
  </div>
</template>
