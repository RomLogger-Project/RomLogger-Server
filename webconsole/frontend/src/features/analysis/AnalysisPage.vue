<script setup lang="ts">
// 解析ワークスペース. All state that defines "what is shown" lives in the URL query:
//   ?run=ID | ?from=ISO&to=ISO (UTC), &params=P8,P25, &preset=engine, &basis=captured|received
// (run + from/to = a zoomed part of that run.)
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { REAL, api, type Parameter, type RunItem, type Series, type SeriesResponse } from '@/shared/api'
import { store } from '@/shared/store'
import { PRESETS, resolvePreset } from '@/features/analysis/presets'
import { fmtDateTime, fmtNum, fmtTime, localDate } from '@/shared/time'
import { icons } from '@/shared/icons'
import { addDays, isDate, localInputToUtcIso, utcToLocalInput } from '@/shared/datetime'
import { SERIES_COLORS, seriesKey, type Layout } from '@/features/analysis/seriesChart'
import StateBlock from '@/shared/components/StateBlock.vue'
import SeriesChart from '@/features/analysis/SeriesChart.vue'
import { runTitle } from './useRuns'
import UserPresetMenu from './UserPresetMenu.vue'
import { resolveUserPreset, type UserPreset } from './userPresets'

const route = useRoute()
const router = useRouter()
const vid = store.vehicleId
const one = (v: unknown) => (typeof v === 'string' && v ? v : undefined)

const q = computed(() => ({
  run: one(route.query.run), from: one(route.query.from), to: one(route.query.to),
  params: (one(route.query.params) ?? '').split(',').filter(Boolean),
  preset: PRESETS.find((p) => p.key === route.query.preset)?.key,
  basis: route.query.basis === 'received' ? 'received' as const : 'captured' as const,
}))
function patch(p: Record<string, string | undefined>) {
  const next: Record<string, string> = {}
  for (const [k, v] of Object.entries({ ...route.query, ...p })) if (typeof v === 'string' && v) next[k] = v
  void router.replace({ query: next })
}

const limits = computed(() => store.status?.limits ?? {})
const maxParams = computed(() => limits.value.series_max_params ?? 8)
const maxSpanH = computed(() => limits.value.series_max_span_hours ?? 24)

// ---- target: run or explicit time range -------------------------------------------------
const mode = ref<'run' | 'range'>(q.value.run || !q.value.from ? 'run' : 'range')
const runs = ref<RunItem[]>([])
const runsLoading = ref(false)
const runsError = ref<string | null>(null)
const runsDate = ref('')
async function loadRuns() {
  if (!vid) return
  runsLoading.value = true; runsError.value = null
  try {
    const today = localDate(Date.now(), store.displayTz)
    const days = limits.value.runs_max_days ?? 92
    const range = isDate(runsDate.value) ? { from_date: runsDate.value, to_date: runsDate.value } : { from_date: addDays(today, -(days - 1)), to_date: today }
    runs.value = (await api.runs(vid, { ...range, data: REAL, limit: 200 })).items
  } catch (e) { runsError.value = (e as Error).message; runs.value = [] } finally { runsLoading.value = false }
}
watch(runsDate, loadRuns, { immediate: true })

const runItems = computed(() => {
  const items = runs.value.map((r) => ({ title: runTitle(r, store.displayTz), value: r.run_id }))
  if (q.value.run && !items.some((i) => i.value === q.value.run)) items.unshift({ title: tx('analysis.outsideTheListPeriod', { run: q.value.run.slice(0, 8) }), value: q.value.run })
  return items
})
function pickRun(id: string | null) { patch({ run: id ?? undefined, from: undefined, to: undefined }) }

const fromLocal = ref('')
const toLocal = ref('')
const rangeError = ref<string | null>(null)
watch(() => [q.value.from, q.value.to], ([f, t]) => {
  fromLocal.value = f ? utcToLocalInput(f, store.displayTz) : ''
  toLocal.value = t ? utcToLocalInput(t, store.displayTz) : ''
}, { immediate: true })
function applyRange() {
  const f = localInputToUtcIso(fromLocal.value, store.displayTz), t = localInputToUtcIso(toLocal.value, store.displayTz)
  if (!f || !t) { rangeError.value = tx('analysis.enterTheStartAndEnd'); return }
  const span = Date.parse(t) - Date.parse(f)
  if (span <= 0) { rangeError.value = tx('analysis.theEndMustBeAfter'); return }
  if (span > maxSpanH.value * 3600_000) { rangeError.value = tx('analysis.theTimeRangeCanBe', { hours: maxSpanH.value }); return }
  rangeError.value = null
  patch({ run: undefined, from: f, to: t })
}
function setMode(m: 'run' | 'range') {
  mode.value = m
  // Switching to the range form starts from what is currently displayed.
  if (m === 'range' && !fromLocal.value && resp.value?.window) {
    fromLocal.value = utcToLocalInput(resp.value.window.from, store.displayTz)
    toLocal.value = utcToLocalInput(resp.value.window.to, store.displayTz)
  }
}

// ---- parameters and presets -------------------------------------------------------------
const parameters = ref<Parameter[]>([])
const paramsLoading = ref(false)
const paramsError = ref<string | null>(null)
const plottable = computed(() => parameters.value.filter((p) => !p.is_position))
const activePreset = computed(() => PRESETS.find((p) => p.key === q.value.preset) ?? null)
const resolved = computed(() => (activePreset.value ? resolvePreset(activePreset.value, parameters.value) : []))
const missingItems = computed(() => (paramsLoading.value ? [] : resolved.value.filter((r) => !r.parameter).map((r) => r.label)))
const resolvedIds = computed(() => [...new Set(resolved.value.flatMap((r) => (r.parameter ? [r.parameter.parameter_id] : [])))].slice(0, maxParams.value))

let paramSeq = 0
watch(() => q.value.run, async (run) => {
  if (!vid) return
  const seq = ++paramSeq
  paramsLoading.value = true; paramsError.value = null
  try {
    const items = (await api.parameters(vid, run)).items
    if (seq === paramSeq) parameters.value = items
  } catch (e) {
    if (seq === paramSeq) { paramsError.value = (e as Error).message; parameters.value = [] }
  } finally { if (seq === paramSeq) paramsLoading.value = false }
}, { immediate: true })
// A preset defines the selection: re-resolve whenever the available parameters change.
watch([resolvedIds, activePreset, paramsLoading], () => {
  if (!activePreset.value || paramsLoading.value || paramsError.value) return
  const ids = resolvedIds.value.join(',')
  if (ids !== q.value.params.join(',')) patch({ params: ids || undefined })
})

const paramItems = computed(() => {
  const items = plottable.value.map((p) => ({
    value: p.parameter_id, title: `${p.parameter_id}  ${p.name ?? ''}`.trim(),
    sub: tx('common.joinUnitKind', { unit: p.unit_conflict ? p.units_seen.map((u) => u ?? tx('analysis.noUnit')).join(' / ') + tx('analysis.multipleUnits') : p.unit ?? tx('analysis.noUnit'), kind: p.sensor_kind }),
  }))
  for (const id of q.value.params) if (!items.some((i) => i.value === id)) items.push({ value: id, title: id, sub: tx('analysis.notInThisRecording') })
  return items
})
const tooMany = ref(false)
function setParams(ids: string[]) {
  tooMany.value = ids.length > maxParams.value
  patch({ params: ids.slice(0, maxParams.value).join(',') || undefined, preset: undefined })
}
function setPreset(key: string | null) { patch({ preset: key ?? undefined }) }
// Saved (browser) presets: IDs absent for this target are listed as 未取得, never filled.
const userPresetMissing = ref<string[]>([])
function applyUserPreset(p: UserPreset) {
  const r = resolveUserPreset(p, new Set(plottable.value.map((x) => x.parameter_id)))
  userPresetMissing.value = r.missing
  tooMany.value = r.found.length > maxParams.value
  patch({ params: r.found.slice(0, maxParams.value).join(',') || undefined, preset: undefined })
}

// ---- series ------------------------------------------------------------------------------
const resp = ref<SeriesResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const zoom = ref<[number, number] | null>(null)
const hasTarget = computed(() => Boolean(q.value.run || (q.value.from && q.value.to)))
let seq = 0
async function load() {
  const my = ++seq
  zoom.value = null
  if (!vid || !hasTarget.value || !q.value.params.length) { resp.value = null; error.value = null; loading.value = false; return }
  loading.value = true; error.value = null
  try {
    const r = await api.series(vid, {
      parameter_ids: q.value.params, data: REAL, run_id: q.value.run, from: q.value.from, to: q.value.to, time_basis: q.value.basis,
    })
    if (my === seq) resp.value = r
  } catch (e) {
    if (my === seq) { error.value = (e as Error).message; resp.value = null }
  } finally { if (my === seq) loading.value = false }
}
watch(() => [q.value.run, q.value.from, q.value.to, q.value.params.join(','), q.value.basis], load, { immediate: true })

const emptyText = computed(() => {
  if (!hasTarget.value) return tx('analysis.selectARecordingOrA')
  if (!q.value.params.length) return activePreset.value && !paramsLoading.value ? tx('analysis.thisRecordingHasNoneOf') : tx('analysis.selectParametersToShow')
  if (resp.value?.notes.includes('empty_run')) return tx('analysis.thisRecordingHasNoData')
  return tx('analysis.noDataInThisRange')
})
const hasPoints = computed(() => Boolean(resp.value?.series.some((s) => s.points.some(Boolean))))
const downsampled = computed(() => resp.value?.series.filter((s) => s.downsampled) ?? [])
const conflicts = computed(() => (resp.value?.notes ?? []).filter((n) => n.startsWith('unit_conflict:')).map((n) => n.slice('unit_conflict:'.length)))
const colorOf = (s: Series) => SERIES_COLORS[(resp.value?.series.indexOf(s) ?? 0) % SERIES_COLORS.length]
const shownPoints = (s: Series) => s.points.reduce((n, p) => n + (p ? 1 : 0), 0)
/** First/last sample time; the date is added only when the shown window crosses midnight. */
const statTime = (t: string | null | undefined) => {
  const w = resp.value?.window
  return w && localDate(w.from, store.displayTz) === localDate(w.to, store.displayTz) ? fmtTime(t, store.displayTz) : fmtDateTime(t, store.displayTz)
}
// Entering without a target: offer the newest run whose ECU values are of the shown data class
// (a mixed run does not tell which sensor is real, so it is not offered).
const latestRun = computed(() => runs.value.find((r) => r.ecu_observations > 0 && r.data_class === 'real_only') ?? null)
function showLatest() {
  if (!latestRun.value) return
  mode.value = 'run'
  patch({ run: latestRun.value.run_id, from: undefined, to: undefined, ...(q.value.params.length || q.value.preset ? {} : { preset: 'engine' }) })
}
const MISSING: Record<string, string> = { not_defined: tx('analysis.notMeasured'), no_values_in_range: tx('analysis.noDataInThisRange2') }

// ---- layout / zoom -----------------------------------------------------------------------
const layout = computed<Layout>({
  get: () => (store.layout === 'overlay' ? 'overlay' : 'stack'),
  set: (v) => { store.layout = v },
})
const shownLayout = ref<Layout>('stack')
function refetchZoom() {
  if (!zoom.value) return
  patch({ from: new Date(Math.floor(zoom.value[0])).toISOString(), to: new Date(Math.ceil(zoom.value[1])).toISOString() })
}
const partialRun = computed(() => Boolean(q.value.run && (q.value.from || q.value.to)))
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card>
      <v-card-text class="d-flex flex-column ga-3">
        <div class="d-flex flex-wrap align-center ga-2">
          <span class="text-subtitle-2">{{ tx('common.target') }}</span>
          <v-btn-toggle :model-value="mode" mandatory density="compact" variant="outlined" @update:model-value="setMode">
            <v-btn value="run" size="small" data-test="mode-run">{{ tx('common.recording') }}</v-btn>
            <v-btn value="range" size="small" data-test="mode-range">{{ tx('analysis.timeRange') }}</v-btn>
          </v-btn-toggle>
        </div>

        <v-row v-if="mode === 'run'" density="compact">
          <v-col cols="12" md="8">
            <v-autocomplete :model-value="q.run ?? null" :items="runItems" :loading="runsLoading" :label="tx('analysis.selectARecording')"
                            :hint="runsDate ? tx('common.recordingsOn', { date: runsDate }) : tx('analysis.recordingsInTheLastDays', { days: limits.runs_max_days ?? 92 })" persistent-hint
                            :error-messages="runsError ?? undefined" :no-data-text="tx('common.noRecordingsInThisPeriod')"
                            density="compact" variant="outlined" clearable data-test="run-select" @update:model-value="pickRun" />
          </v-col>
          <v-col cols="12" md="4">
            <v-text-field v-model="runsDate" type="date" :label="tx('analysis.filterByDate')" density="compact" variant="outlined" clearable
                          hide-details data-test="run-date" />
          </v-col>
        </v-row>
        <v-row v-else density="compact">
          <v-col cols="12" sm="5">
            <v-text-field v-model="fromLocal" type="datetime-local" step="1" :label="tx('common.start')" density="compact" variant="outlined" hide-details data-test="range-from" />
          </v-col>
          <v-col cols="12" sm="5">
            <v-text-field v-model="toLocal" type="datetime-local" step="1" :label="tx('common.end')" density="compact" variant="outlined" hide-details data-test="range-to" />
          </v-col>
          <v-col cols="12" sm="2"><v-btn block color="primary" data-test="range-apply" @click="applyRange">{{ tx('analysis.apply') }}</v-btn></v-col>
          <v-col cols="12" class="text-caption" :class="rangeError ? 'text-error' : 'text-medium-emphasis'">
            {{ rangeError ?? tx('analysis.upToHours', { hours: maxSpanH }) }}
          </v-col>
        </v-row>
        <div v-if="partialRun" class="d-flex flex-wrap align-center ga-2 text-body-2">
          <v-chip size="small" color="info" variant="tonal" label>{{ tx('analysis.showingPartOfTheRecording') }}</v-chip>
          <span>{{ fmtDateTime(resp?.window?.from ?? q.from, store.displayTz) }} – {{ fmtTime(resp?.window?.to ?? q.to, store.displayTz) }}</span>
          <v-btn size="small" data-test="zoom-reset" @click="patch({ from: undefined, to: undefined })">{{ tx('analysis.showAll') }}</v-btn>
        </div>

        <v-divider />

        <div>
          <div class="text-subtitle-2 mb-1">{{ tx('common.parameters') }}</div>
          <div class="d-flex flex-wrap ga-2 mb-2">
            <v-btn v-for="p in PRESETS" :key="p.key" size="small" :title="p.description" :data-test="'preset-' + p.key"
                   :color="q.preset === p.key ? 'primary' : undefined" :variant="q.preset === p.key ? 'flat' : 'tonal'" @click="setPreset(p.key)">
              {{ p.title }}
            </v-btn>
            <v-btn size="small" data-test="preset-custom" :color="!q.preset ? 'primary' : undefined" :variant="!q.preset ? 'flat' : 'tonal'"
                   @click="setPreset(null)">{{ tx('analysis.custom') }}</v-btn>
            <UserPresetMenu :current="{ parameter_ids: q.params }" @apply="applyUserPreset" />
          </div>
          <div v-if="userPresetMissing.length" class="text-caption text-medium-emphasis mb-1" data-test="user-preset-missing">
            {{ tx('analysis.notInThisRecording2', { names: userPresetMissing.join(tx('common.separator')) }) }}
          </div>
          <v-autocomplete :model-value="q.params" :items="paramItems" :loading="paramsLoading" multiple chips closable-chips
                          :label="tx('analysis.searchParametersIdOrName')" density="compact" variant="outlined" :prepend-inner-icon="icons.search"
                          :error-messages="paramsError ?? (tooMany ? tx('analysis.upToParametersCanBe', { max: maxParams }) : undefined)"
                          :hint="tx('common.upToParameters', { max: maxParams })"
                          persistent-hint :no-data-text="tx('analysis.noMatchingParameters')" data-test="param-select" @update:model-value="setParams">
            <template #item="{ props: ip, item }">
              <v-list-item v-bind="ip" :subtitle="item.sub" />
            </template>
          </v-autocomplete>

          <div v-if="activePreset" class="mt-2" data-test="preset-items">
            <div class="text-caption text-medium-emphasis mb-1">{{ tx('common.joinTitleDescription', { title: activePreset.title, description: activePreset.description }) }}</div>
            <!-- found items are already shown as chips in the field above -->
            <div v-if="missingItems.length" class="text-caption text-medium-emphasis" data-test="preset-item-missing">
              {{ tx('analysis.notInThisRecording2', { names: missingItems.join(tx('common.separator')) }) }}
            </div>
            <v-alert v-if="activePreset.note" type="info" variant="tonal" density="compact" class="mt-2 text-body-2" data-test="preset-note">
              {{ activePreset.note }}
            </v-alert>
          </div>
        </div>
      </v-card-text>
    </v-card>

    <v-card>
      <v-card-text>
        <div class="d-flex flex-wrap align-center ga-2 mb-1">
          <v-chip v-if="downsampled.length" size="small" color="warning" variant="tonal" label data-test="downsampled-badge"
                  :title="downsampled.map((s) => tx('analysis.originalPoints', { id: s.parameter_id, count: s.raw_count })).join(' / ')">
            {{ tx('analysis.downsampledOriginalPoints', { count: fmtNum(Math.max(...downsampled.map((s) => s.raw_count)), 0) }) }}
          </v-chip>
          <v-spacer />
          <v-btn-toggle :model-value="q.basis" mandatory density="compact" variant="outlined" data-test="basis"
                        @update:model-value="(v: string) => patch({ basis: v === 'received' ? 'received' : undefined })">
            <v-btn value="captured" size="small">{{ tx('analysis.captureTime') }}</v-btn>
            <v-btn value="received" size="small">{{ tx('analysis.receiveTime') }}</v-btn>
          </v-btn-toggle>
          <v-btn-toggle v-model="layout" mandatory density="compact" variant="outlined" data-test="layout">
            <v-btn value="overlay" size="small" :title="tx('analysis.overlayWithOneAxisPer')">{{ tx('analysis.overlay') }}</v-btn>
            <v-btn value="stack" size="small" :title="tx('analysis.stackOneChartPerParameter')">{{ tx('analysis.stack') }}</v-btn>
          </v-btn-toggle>
        </div>
        <div v-if="hasPoints && layout === 'overlay' && shownLayout === 'stack'" class="text-caption text-medium-emphasis mb-2">{{ tx('analysis.chartsAreStackedBecauseThere') }}</div>

        <v-btn v-if="!hasTarget && latestRun" color="primary" :prepend-icon="icons.analysis" class="my-1" data-test="show-latest" @click="showLatest">
          {{ tx('analysis.showTheLatestRecording', { time: fmtDateTime(latestRun.first_captured_at, store.displayTz, false) }) }}
        </v-btn>
        <StateBlock :loading="loading" :error="error" :empty="!hasPoints && !(resp && resp.series.length)" :empty-text="emptyText">
          <template v-if="resp">
            <v-alert v-if="!hasPoints" type="info" variant="tonal" class="my-2" data-test="state-empty">{{ emptyText }}</v-alert>
            <template v-else>
              <SeriesChart :series="resp.series" :markers="resp.markers" :layout="layout" :tz="store.displayTz"
                           @zoom="(z) => (zoom = z)" @layout="(l) => (shownLayout = l)" />
              <div class="d-flex flex-wrap align-center ga-2 mt-1 text-caption text-medium-emphasis">
                <v-btn size="small" :prepend-icon="icons.refresh" :disabled="!zoom || q.basis === 'received'" data-test="refetch-zoom" @click="refetchZoom">
                  {{ tx('analysis.reloadThisRange') }}
                </v-btn>
                <span v-if="zoom">{{ tx('analysis.showsInMoreDetail', { from: fmtTime(zoom[0], store.displayTz), to: fmtTime(zoom[1], store.displayTz) }) }}</span>
                <span v-else>{{ tx('analysis.dragUseTheWheelOr') }}</span>
                <span v-if="zoom && q.basis === 'received'">{{ tx('analysis.reloadingIsAvailableWhenShowing') }}</span>
              </div>
            </template>
          </template>
        </StateBlock>
      </v-card-text>
    </v-card>

    <v-card v-if="resp && resp.series.length && !loading && !error">
      <v-card-text>
        <div class="text-subtitle-2 mb-2">{{ tx('analysis.statistics') }}</div>
        <v-alert v-for="pid in conflicts" :key="pid" type="warning" variant="tonal" density="compact" class="mb-2 text-body-2" data-test="unit-conflict">
          <span class="mono">{{ pid }}</span> {{ tx('analysis.unitsDifferBetweenRecordingsSo') }}
        </v-alert>
        <v-table density="compact" class="stats-table" data-test="analysis-stats">
          <thead>
            <tr>
              <th>{{ tx('common.parameters') }}</th><th>ID</th><th>{{ tx('common.unit') }}</th><th>{{ tx('common.type') }}</th><th class="text-right">{{ tx('common.count') }}</th><th class="text-right">{{ tx('common.missing') }}</th>
              <th class="text-right">{{ tx('analysis.min') }}</th><th class="text-right">{{ tx('common.max') }}</th><th class="text-right">{{ tx('analysis.mean') }}</th><th>{{ tx('common.first') }}</th><th>{{ tx('common.last') }}</th><th>{{ tx('analysis.pointsShown') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in resp.series" :key="seriesKey(s)">
              <td><span class="dot" :style="{ background: colorOf(s) }" />{{ s.name ?? '—' }}</td>
              <td class="mono">{{ s.parameter_id }}</td>
              <td>{{ s.unit ?? '—' }}</td>
              <td>{{ s.sensor_kind?.toUpperCase() ?? '—' }}</td>
              <template v-if="s.missing_reason">
                <td colspan="8" class="text-medium-emphasis" data-test="series-missing">{{ MISSING[s.missing_reason] ?? s.missing_reason }}</td>
              </template>
              <template v-else>
                <td class="text-right">{{ fmtNum(s.stats?.count, 0) }}</td>
                <td class="text-right">{{ fmtNum(s.stats?.missing_count, 0) }}</td>
                <td class="text-right">{{ fmtNum(s.stats?.min, 3) }}</td>
                <td class="text-right">{{ fmtNum(s.stats?.max, 3) }}</td>
                <td class="text-right">{{ fmtNum(s.stats?.mean, 3) }}</td>
                <td :title="fmtDateTime(s.stats?.first, store.displayTz)">{{ statTime(s.stats?.first) }}</td>
                <td :title="fmtDateTime(s.stats?.last, store.displayTz)">{{ statTime(s.stats?.last) }}</td>
                <td class="text-no-wrap">
                  {{ fmtNum(shownPoints(s), 0) }}<span v-if="s.downsampled" class="text-warning" :title="tx('analysis.originalPoints2', { count: fmtNum(s.raw_count, 0) })">{{ tx('analysis.downsampled') }}</span>
                </td>
              </template>
            </tr>
          </tbody>
        </v-table>
      </v-card-text>
    </v-card>
  </div>
</template>

<style scoped>
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
.stats-table :deep(td), .stats-table :deep(th) { white-space: nowrap; padding-inline: 10px !important; }
</style>
