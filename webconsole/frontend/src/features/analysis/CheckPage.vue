<script setup lang="ts">
// 点検: what needs attention in one recording, found by the server (docs/analysis.md §7).
//   ?run=ID; without it the newest recording is opened.
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { icons } from '@/shared/icons'
import { isDate } from '@/shared/datetime'
import { store } from '@/shared/store'
import { fmtNum, fmtTime } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import { analysisApi, type CheckRow, type ChecksResponse, type Finding } from './analysisApi'
import CheckChart from './CheckChart.vue'
import type { PanelLimit } from './checkChart'
import { barOf, checkName, findingText, limitText, rangeText, roleName, unitText, valueText, WHY } from './checkText'
import { runTitle, useRuns } from './useRuns'

const route = useRoute()
const router = useRouter()
const { runs, loading: runsLoading, error: runsError, load: loadRuns } = useRuns()
const run = computed(() => (typeof route.query.run === 'string' && route.query.run ? route.query.run : null))
const date = ref('')
const pick = (id: string | null) => router.replace({ query: id ? { run: id } : {} })
watch(date, async () => {
  await loadRuns(isDate(date.value) ? date.value : undefined)
  if (run.value || date.value) return
  const newest = runs.value.find((r) => r.ecu_observations > 0 && r.data_class === 'real_only')
  if (newest) await pick(newest.run_id)
}, { immediate: true })
const runItems = computed(() => {
  const items = runs.value.map((r) => ({ title: runTitle(r, store.displayTz), value: r.run_id }))
  if (run.value && !items.some((i) => i.value === run.value)) items.unshift({ title: tx('analysis.outsideTheListPeriod', { run: run.value.slice(0, 8) }), value: run.value })
  return items
})

const resp = ref<ChecksResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let seq = 0
watch(run, async () => {
  const my = ++seq, vid = store.vehicleId
  resp.value = null; error.value = null
  if (!vid || !run.value) { loading.value = false; return }
  loading.value = true
  try {
    const r = await analysisApi.checks(vid, run.value)
    if (my === seq) resp.value = r
  } catch (e) { if (my === seq) error.value = (e as Error).message } finally { if (my === seq) loading.value = false }
}, { immediate: true })

const findings = computed(() => (resp.value?.findings ?? []).map((f) => ({ ...f, text: findingText(f, store.displayTz) })))
const LEVEL = {
  ok: { text: tx('analysis.levelOk'), color: undefined }, note: { text: tx('analysis.levelNote'), color: 'warning' },
  attention: { text: tx('analysis.levelAttention'), color: 'error' },
} as const
const rows = computed(() => (resp.value?.checks ?? []).map((c) => ({ ...c, bar: barOf(c.limit, c.min, c.max) })))
const ms = (t: string) => Date.parse(t)
const limits = computed(() => {
  const out: Record<string, PanelLimit> = {}
  for (const c of resp.value?.checks ?? []) {
    const ranges = c.condition === 'full_throttle' ? c.episodes.map((e): [number, number] => [ms(e.from), ms(e.to)]) : undefined
    for (const p of c.parameter_ids) out[p] = { limit: c.limit, ranges }
  }
  return out
})
const names = computed(() => Object.fromEntries(Object.entries(resp.value?.parameters ?? {}).flatMap(([p, role]) => { const n = roleName(role); return n ? [[p, n]] : [] })))

// The whole drive: the checked parameters that need attention first, then the driving condition.
const flowParams = computed(() => {
  const of = (level: CheckRow['level']) => (resp.value?.checks ?? []).filter((c) => c.level === level).map((c) => c.parameter_ids[0])
  const context = (resp.value?.findings ?? []).flatMap((f) => f.evidence.parameter_ids)
  return [...new Set([...of('attention'), ...context, ...of('note'), ...of('ok')])].slice(0, 4)
})
const bands = computed(() => (resp.value?.findings ?? []).map((f): [number, number] => {
  const from = Math.min(ms(f.from), ...f.related.map((r) => ms(r.from)))
  // A learned value stays low for the rest of the drive; the moment is the fall itself.
  const to = f.kind === 'fell' ? ms(f.evidence.to) : Math.max(ms(f.to), ms(f.from) + 1000)
  return [from, to]
}))
const seriesLink = (f: Finding) => ({ path: '/analysis/series', query: { run: run.value!, params: f.evidence.parameter_ids.join(','), from: f.evidence.from, to: f.evidence.to } })
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card>
      <v-card-text>
        <v-row density="compact">
          <v-col cols="12" md="8">
            <v-autocomplete :model-value="run" :items="runItems" :loading="runsLoading" :label="tx('analysis.selectARecording')"
                            :error-messages="runsError ?? undefined" :no-data-text="tx('common.noRecordingsInThisPeriod')"
                            density="compact" variant="outlined" hide-details="auto" data-test="run-select" @update:model-value="pick" />
          </v-col>
          <v-col cols="12" md="4">
            <v-text-field v-model="date" type="date" :label="tx('analysis.filterByDate')" density="compact" variant="outlined" clearable hide-details data-test="run-date" />
          </v-col>
        </v-row>
      </v-card-text>
    </v-card>

    <StateBlock :loading="loading || (!run && runsLoading)" :error="error" :empty="!resp" :empty-text="run ? undefined : tx('common.noRecordingsInThisPeriod')">
      <template v-if="resp">
        <v-card v-if="!findings.length" data-test="check-none">
          <v-card-text>
            <div class="text-h6">{{ rows.length ? tx('analysis.nothingNeedsAttention') : tx('analysis.nothingCouldBeChecked') }}</div>
            <div v-if="rows.length" class="text-body-2 text-medium-emphasis">{{ tx('analysis.checkedCount', { count: rows.length }) }}</div>
          </v-card-text>
        </v-card>

        <v-card v-for="(f, i) in findings" :key="f.check" :class="{ 'mt-3': i }" data-test="check-finding">
          <v-card-text>
            <v-chip v-if="i === 0" color="error" variant="flat" size="small" label class="mb-3">{{ tx('analysis.needsAttention', { count: findings.length }) }}</v-chip>
            <v-row>
              <v-col cols="12" md="5">
                <h2 class="text-h6">{{ f.text.title }}</h2>
                <div class="big" data-test="check-big">{{ f.text.big }}</div>
                <div class="text-body-2 text-medium-emphasis mb-2">{{ f.text.when }}</div>
                <ul class="pl-5 mb-3 text-body-2"><li v-for="t in f.text.facts" :key="t">{{ t }}</li></ul>
                <dl class="text-body-2">
                  <dt>{{ tx('analysis.meaning') }}</dt><dd>{{ f.text.meaning }}</dd>
                  <dt>{{ tx('analysis.lookNext') }}</dt><dd>{{ f.text.next }}</dd>
                </dl>
              </v-col>
              <v-col cols="12" md="7">
                <CheckChart :run="resp.run_id" :from="f.evidence.from" :to="f.evidence.to" :parameter-ids="f.evidence.parameter_ids"
                            :limits="limits" :names="names" :label="f.text.title" />
                <div class="d-flex flex-wrap align-center ga-2 mt-1">
                  <span class="text-caption text-medium-emphasis">{{ tx('analysis.evidenceLegend') }}</span>
                  <v-spacer />
                  <v-btn size="small" :prepend-icon="icons.analysis" :to="seriesLink(f)" data-test="check-open-series">{{ tx('analysis.openInSeries') }}</v-btn>
                </div>
              </v-col>
            </v-row>
          </v-card-text>
        </v-card>
        <div v-if="resp.truncated" class="text-caption text-medium-emphasis mt-2">{{ tx('analysis.tooManyToCheck') }}</div>

        <v-card v-if="rows.length" class="mt-3" data-test="check-rows">
          <v-card-text>
            <h2 class="text-subtitle-1">{{ tx('analysis.checksTitle') }}</h2>
            <div class="text-caption text-medium-emphasis">{{ tx('analysis.checksLegend') }}</div>
            <div v-for="c in rows" :key="c.check" class="chk" :data-test="'check-row-' + c.check">
              <div>{{ checkName(c.check) }}
                <div class="text-caption text-medium-emphasis">{{ limitText(c.limit, c.unit) }}<template v-if="c.condition === 'full_throttle'"> · {{ tx('analysis.atFullThrottle') }}</template></div>
              </div>
              <div class="bar" aria-hidden="true">
                <i :style="{ left: c.bar.usual[0] + '%', width: c.bar.usual[1] - c.bar.usual[0] + '%' }" />
                <u :class="c.level" :style="{ left: c.bar.seen[0] + '%', width: `max(4px, ${c.bar.seen[1] - c.bar.seen[0]}%)` }" />
              </div>
              <div class="val">{{ rangeText(c.min, c.max, c.unit) }}
                <div><v-chip size="x-small" label variant="tonal" :color="LEVEL[c.level].color">{{ LEVEL[c.level].text }}</v-chip></div>
              </div>
            </div>
            <div class="text-caption text-medium-emphasis mt-3">{{ tx('analysis.checkSource') }}</div>
          </v-card-text>
        </v-card>

        <v-card v-if="resp.not_judged.length" class="mt-3" data-test="check-skipped">
          <v-card-text>
            <h2 class="text-subtitle-1">{{ tx('analysis.notJudgedTitle') }}</h2>
            <v-table density="compact">
              <thead><tr><th>{{ tx('common.parameters') }}</th><th>{{ tx('analysis.reason') }}</th></tr></thead>
              <tbody><tr v-for="n in resp.not_judged" :key="n.check"><td>{{ checkName(n.check) }}</td><td>{{ WHY[n.reason] ?? n.reason }}</td></tr></tbody>
            </v-table>
          </v-card-text>
        </v-card>

        <v-card v-if="resp.wrong_readings.length" class="mt-3" data-test="check-wrong">
          <v-card-text>
            <h2 class="text-subtitle-1">{{ tx('analysis.wrongTitle') }}</h2>
            <div class="text-caption text-medium-emphasis">{{ tx('analysis.wrongText') }}</div>
            <v-table density="compact">
              <thead><tr><th>{{ tx('common.parameters') }}</th><th class="text-right">{{ tx('common.count') }}</th><th class="text-right">{{ tx('analysis.example') }}</th><th>{{ tx('common.first') }}</th><th>{{ tx('common.last') }}</th></tr></thead>
              <tbody>
                <tr v-for="w in resp.wrong_readings" :key="w.parameter_id">
                  <td>{{ names[w.parameter_id] ?? w.name ?? w.parameter_id }}<span v-if="unitText(w.unit)" class="text-medium-emphasis"> [{{ unitText(w.unit) }}]</span></td>
                  <td class="text-right">{{ fmtNum(w.readings, 0) }}</td><td class="text-right">{{ valueText(w.example, w.unit) }}</td>
                  <td>{{ fmtTime(w.from, store.displayTz) }}</td><td>{{ fmtTime(w.to, store.displayTz) }}</td>
                </tr>
              </tbody>
            </v-table>
          </v-card-text>
        </v-card>

        <v-card v-if="resp.window && flowParams.length" class="mt-3" data-test="check-flow">
          <v-card-text>
            <h2 class="text-subtitle-1">{{ tx('analysis.flowTitle') }}</h2>
            <div v-if="bands.length" class="text-caption text-medium-emphasis mb-2">{{ tx('analysis.flowLegend') }}</div>
            <CheckChart :run="resp.run_id" :from="resp.window.from" :to="resp.window.to" :parameter-ids="flowParams"
                        :limits="limits" :names="names" :bands="bands" :label="tx('analysis.flowTitle')" />
          </v-card-text>
        </v-card>
      </template>
    </StateBlock>
  </div>
</template>

<style scoped>
h2 { margin: 0; }
.big { font-size: 34px; font-weight: 700; line-height: 1.25; font-variant-numeric: tabular-nums; }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 14px; }
dt { opacity: .7; }
.chk { display: grid; grid-template-columns: minmax(0, 15em) minmax(0, 1fr) minmax(0, 11em); gap: 4px 20px; align-items: center; padding: 10px 0; border-bottom: thin solid rgba(var(--v-border-color), var(--v-border-opacity)); }
.val { text-align: right; font-weight: 700; font-variant-numeric: tabular-nums; }
.bar { position: relative; height: 14px; border-radius: 3px; background: rgba(var(--v-theme-on-surface), .05); }
.bar i { position: absolute; top: 0; height: 100%; border-radius: 3px; background: rgba(var(--v-theme-on-surface), .2); }
.bar u { position: absolute; top: 4px; height: 6px; border-radius: 3px; background: rgb(var(--v-theme-on-surface)); }
.bar u.attention { background: rgb(var(--v-theme-error)); }
.bar u.note { background: rgb(var(--v-theme-warning)); }
@media (max-width: 700px) { .chk { grid-template-columns: minmax(0, 1fr) auto; } .chk .bar { grid-column: 1 / -1; grid-row: 2; } }
</style>
