<script setup lang="ts">
// Sub-navigation of the analysis feature. The current targets travel between views:
// check and time series use ?run=, the comparison views use ?targets=.
import { tx } from '@/shared/i18n'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { parseTargets, runToken } from './targets'

const route = useRoute()
const VIEWS = [
  { path: '/analysis', title: tx('analysis.check') },
  { path: '/analysis/series', title: tx('analysis.timeSeries') },
  { path: '/analysis/compare', title: tx('analysis.compareStatistics') },
  { path: '/analysis/distribution', title: tx('analysis.distributionScatter') },
  { path: '/analysis/quality', title: tx('analysis.dataQuality') },
]
const links = computed(() => {
  const run = typeof route.query.run === 'string' ? route.query.run : undefined
  const targets = typeof route.query.targets === 'string' ? route.query.targets : run ? runToken(run) : undefined
  const params = typeof route.query.params === 'string' ? route.query.params : undefined
  const firstRun = parseTargets(targets).find((t) => t.kind === 'run')?.value ?? run
  return VIEWS.map((v) => ({
    ...v,
    to: { path: v.path, query: v.path === '/analysis' ? { ...(firstRun ? { run: firstRun } : {}) }
      : v.path === '/analysis/series' ? { ...(firstRun ? { run: firstRun } : {}), ...(params ? { params } : {}) }
      : { ...(targets ? { targets } : {}), ...(params && v.path === '/analysis/compare' ? { params } : {}) } },
  }))
})
</script>

<template>
  <v-tabs :model-value="route.path" density="compact" color="primary" class="mb-1" data-test="analysis-tabs">
    <v-tab v-for="l in links" :key="l.path" :value="l.path" :to="l.to" exact :data-test="'tab-' + l.path.split('/').pop()">{{ l.title }}</v-tab>
  </v-tabs>
</template>
