<script setup lang="ts">
// Loads the series of one time range and draws them with the usual ranges (checkChart.ts).
import { computed, ref, watch } from 'vue'
import { useDisplay, useTheme } from 'vuetify'
import { REAL, api, type Series } from '@/shared/api'
import { VChart } from '@/shared/charts/echarts'
import StateBlock from '@/shared/components/StateBlock.vue'
import { store } from '@/shared/store'
import { buildCheckChart, type PanelLimit } from './checkChart'
import { oneAtATime } from './queue'

const props = defineProps<{
  run: string; from: string; to: string; parameterIds: string[]
  limits: Record<string, PanelLimit>; names: Record<string, string>; bands?: [number, number][]; label: string
}>()
const theme = useTheme()
const { smAndDown } = useDisplay()
const series = ref<Series[]>([])
const loading = ref(true)
const error = ref<string | null>(null)
let seq = 0
watch(() => [props.run, props.from, props.to, props.parameterIds.join(',')], async () => {
  const my = ++seq, vid = store.vehicleId
  if (!vid) return
  loading.value = true; error.value = null
  try {
    const r = await oneAtATime(() => (my === seq
      ? api.series(vid, { parameter_ids: props.parameterIds, data: REAL, run_id: props.run, from: props.from, to: props.to }) : Promise.resolve(null)))
    if (my === seq && r) series.value = r.series
  } catch (e) { if (my === seq) { error.value = (e as Error).message; series.value = [] } } finally { if (my === seq) loading.value = false }
}, { immediate: true })
const built = computed(() => buildCheckChart({
  series: series.value, limits: props.limits, names: props.names, bands: props.bands, window: [Date.parse(props.from), Date.parse(props.to)],
  tz: store.displayTz, dark: theme.current.value.dark, compact: smAndDown.value,
}))
const empty = computed(() => !series.value.some((s) => s.points.some(Boolean)))
</script>

<template>
  <StateBlock :loading="loading" :error="error" :empty="empty">
    <div role="img" :aria-label="label" :style="{ height: built.height + 'px', width: '100%' }" data-test="check-chart">
      <VChart :option="built.option" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%" />
    </div>
  </StateBlock>
</template>
