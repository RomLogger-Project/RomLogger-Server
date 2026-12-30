<script setup lang="ts">
// CSV export form. The file is downloaded by the browser through a plain link (no fetch),
// so the same session cookie is used and large files stream straight to disk.
import { tx } from '@/shared/i18n'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { REAL, api, type Parameter, type RunItem } from '@/shared/api'
import { currentVehicle, store } from '@/shared/store'
import { fmtNum, localDate } from '@/shared/time'
import { icons } from '@/shared/icons'
import { runTitle } from '@/features/analysis/useRuns'
import { exportAdvice, fetchEstimate, type ExportEstimate, type ExportFormat, type ExportTarget } from './estimate'

const route = useRoute()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const POSITION_IDS = ['gnss.latitude', 'gnss.longitude']

const qRun = String(route.query.run ?? '')
// Everything unless the page was opened for a run or a day.
const target = ref<ExportTarget>(qRun ? 'run' : route.query.from ? 'range' : 'all')
const format = ref<ExportFormat>('long')
const compress = ref(true) // one run or a period: ZIP unless the user wants the plain CSV
const romraider = computed(() => format.value === 'romraider')
const runId = ref(UUID_RE.test(qRun) ? qRun : '')
const today = localDate(Date.now(), store.displayTz)
const from = ref(String(route.query.from ?? today))
const to = ref(String(route.query.to ?? today))
const selected = ref<string[]>([])
const includePosition = ref(false)
const positionShared = computed(() => currentVehicle()?.access.show_position ?? false)
const includeMarkers = ref(true)

const maxDays = computed(() => store.status?.limits.export_max_span_days ?? 31)
const maxRows = computed(() => store.status?.limits.export_max_rows)

// ---- run choices
const runs = ref<RunItem[]>([])
const runsError = ref<string | null>(null)
const runItems = computed(() => {
  const items = runs.value.map((r) => ({ value: r.run_id, title: runTitle(r, store.displayTz) }))
  if (runId.value && !items.some((i) => i.value === runId.value)) items.unshift({ value: runId.value, title: runId.value })
  return items
})
const selectedRun = computed(() => runs.value.find((r) => r.run_id === runId.value))
const classMismatch = computed(() => {
  const r = selectedRun.value
  if (target.value !== 'run' || !r) return false
  return r.real_observations === 0
})

// ---- parameter choices
const params = ref<Parameter[]>([])
const paramsLoading = ref(false)
const paramsError = ref<string | null>(null)
const paramItems = computed(() => params.value.filter((p) => !p.is_position).map((p) => ({
  value: p.parameter_id,
  title: `${p.name ?? p.parameter_id}${p.unit ? ` [${p.unit}]` : ''}`,
  subtitle: tx('export.joinIdKind', { id: p.parameter_id, kind: p.sensor_kind.toUpperCase() }),
})))
const hasPositionParams = computed(() => params.value.some((p) => p.is_position))

async function loadParams() {
  if (!store.vehicleId || target.value === 'all') return
  const rid = target.value === 'run' && runId.value ? runId.value : undefined
  paramsLoading.value = true; paramsError.value = null
  try {
    params.value = (await api.parameters(store.vehicleId, rid)).items
    const ids = new Set(params.value.map((p) => p.parameter_id))
    selected.value = selected.value.filter((id) => ids.has(id))
  } catch (e) { paramsError.value = (e as Error).message; params.value = [] } finally { paramsLoading.value = false }
}
onMounted(async () => {
  if (!store.vehicleId) return
  try { runs.value = (await api.runs(store.vehicleId, { data: REAL, limit: 100 })).items } catch (e) { runsError.value = (e as Error).message }
})
watch([target, runId], loadParams, { immediate: true })

// ---- validation and URL
const problem = computed(() => {
  if (!store.vehicleId) return tx('common.noVehicleSelected')
  if (target.value === 'all') return null
  if (target.value === 'run') return runId.value ? null : tx('export.selectARecording')
  if (!from.value || !to.value) return tx('common.enterTheStartAndEnd')
  if (to.value < from.value) return tx('common.theEndDateMustBe')
  const n = Math.round((Date.parse(to.value) - Date.parse(from.value)) / 86400000) + 1
  return n > maxDays.value ? tx('common.thePeriodCanBeUp', { max: maxDays.value, days: n }) : null
})
const url = computed(() => {
  if (problem.value || !store.vehicleId) return null
  if (romraider.value) {
    return api.exportRomRaiderUrl(store.vehicleId, {
      data: REAL,
      ...(target.value === 'run' ? { run_id: runId.value } : target.value === 'range' ? { from_date: from.value, to_date: to.value } : {}),
    })
  }
  if (target.value === 'all') {
    return api.exportAllUrl(store.vehicleId, { data: REAL, include_position: includePosition.value, include_markers: includeMarkers.value })
  }
  // Latitude/longitude are added only with the explicit checkbox.
  const ids = selected.value.length && includePosition.value ? [...selected.value, ...POSITION_IDS] : selected.value
  return api.exportUrl(store.vehicleId, {
    zip: compress.value,
    data: REAL,
    ...(target.value === 'run' ? { run_id: runId.value } : { from_date: from.value, to_date: to.value }),
    parameter_ids: ids, include_position: includePosition.value, include_markers: includeMarkers.value,
  })
})
// ---- pre-check: row count and size for the current conditions (debounced)
const estimate = ref<ExportEstimate | null>(null)
const estimateError = ref<string | null>(null)
const estimating = ref(false)
let estimateTimer: ReturnType<typeof setTimeout> | undefined
let estimateAbort: AbortController | undefined
watch(url, (u) => {
  clearTimeout(estimateTimer); estimateAbort?.abort()
  estimate.value = null; estimateError.value = null; estimating.value = false
  if (!u) return
  estimateTimer = setTimeout(async () => {
    const ctl = (estimateAbort = new AbortController())
    estimating.value = true
    try {
      const e = await fetchEstimate(u, ctl.signal)
      if (!ctl.signal.aborted) estimate.value = e
    } catch (e) {
      if (!ctl.signal.aborted) estimateError.value = (e as Error).message
    } finally {
      if (!ctl.signal.aborted) estimating.value = false
    }
  }, 400)
}, { immediate: true })
onBeforeUnmount(() => { clearTimeout(estimateTimer); estimateAbort?.abort() })
const advice = computed(() => estimate.value
  ? exportAdvice(estimate.value, { target: target.value, selectedParams: selected.value.length, format: format.value, zip: compress.value }) : null)
// An over-limit request would only return an error, so the link is not offered.
const downloadUrl = computed(() => (advice.value?.level === 'over' ? null : url.value))
const downloadLabel = computed(() => (target.value === 'all' ? tx('export.downloadAllZip')
  : romraider.value || compress.value ? tx('export.downloadZip') : tx('export.downloadCsv')))
const ADVICE_TYPE = { empty: 'info', ok: 'success', large: 'info', over: 'error', unknown: 'info' } as const

const COLUMNS = ['record_id', 'run_id', 'segment_id', 'record_kind', 'captured_at_utc', 'captured_at_local(TZ)', 'received_at_utc',
  'data_class', 'source_kind', 'sensor_kind', 'parameter_id', 'parameter_name', 'unit', 'value', 'event_type', 'profile_revision_id', 'sequence']
</script>

<template>
  <div>
    <v-row density="compact">
      <v-col cols="12" lg="7">
        <v-card>
          <v-card-text class="d-flex flex-column ga-4">
            <div>
              <div class="text-subtitle-2 mb-1">{{ tx('common.target') }}</div>
              <v-radio-group v-model="target" inline hide-details density="compact" class="mb-2" data-test="export-target">
                <v-radio value="all" :label="romraider ? tx('common.all') : tx('export.allZip')" />
                <v-radio value="run" :label="tx('export.oneRecording')" />
                <v-radio value="range" :label="tx('export.period')" />
              </v-radio-group>
              <div v-if="target === 'all'" class="text-caption text-medium-emphasis" data-test="export-all-note">
                <template v-if="romraider">{{ tx('export.exportsAllEcuRecordingsOf') }}</template>
                <template v-else>{{ tx('export.exportsAllRecordingsOfThis') }}</template>
              </div>
              <template v-else-if="target === 'run'">
                <v-autocomplete v-model="runId" :items="runItems" :label="tx('common.recording')" density="compact" variant="outlined" hide-details clearable
                                :no-data-text="tx('common.noRecordings')" data-test="export-run" @update:model-value="(v: string | null) => (runId = v ?? '')" />
                <div v-if="runsError" class="text-caption text-error">{{ tx('export.cannotGetTheListOf', { message: runsError }) }}</div>
                <v-alert v-if="classMismatch" type="warning" variant="tonal" density="compact" class="mt-2" data-test="export-class-mismatch">
                  {{ tx('export.thisRecordingHasNoData') }}
                </v-alert>
              </template>
              <div v-else class="d-flex flex-wrap align-center ga-2">
                <v-text-field v-model="from" type="date" :label="tx('common.startDate')" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="export-from" />
                <v-text-field v-model="to" type="date" :label="tx('common.endDate')" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="export-to" />
                <span class="text-caption text-medium-emphasis">{{ tx('common.upToDays', { max: maxDays }) }}</span>
              </div>
            </div>

            <div>
              <div class="text-subtitle-2 mb-1">{{ tx('export.format') }}</div>
              <v-radio-group v-model="format" inline hide-details density="compact" data-test="export-format-select">
                <v-radio value="long" :label="tx('export.standardAllData')" />
                <v-radio value="romraider" :label="tx('export.romraiderFormatEcuOnly')" />
              </v-radio-group>
              <div v-if="romraider" class="text-caption text-medium-emphasis mt-1" data-test="export-romraider-note">
                {{ tx('export.csvInTheSameLayout') }}
              </div>
              <template v-else-if="target !== 'all'">
                <v-checkbox v-model="compress" :label="tx('export.compressAsZip')" density="compact" hide-details data-test="export-compress" />
                <div v-if="compress" class="text-caption text-medium-emphasis">{{ tx('export.zipHoldsOneCsvPer') }}</div>
              </template>
            </div>

            <div v-if="!romraider">
              <div class="text-subtitle-2 mb-1">{{ tx('common.parameters') }}</div>
              <v-autocomplete v-model="selected" :items="paramItems" item-props multiple chips closable-chips clearable density="compact" variant="outlined"
                              v-if="target !== 'all'" :label="tx('export.parametersAllIfNoneSelected')" :loading="paramsLoading" hide-details :no-data-text="tx('export.noParameters')" data-test="export-params" />
              <div v-if="target !== 'all' && paramsError" class="text-caption mt-1 text-error">{{ tx('export.cannotGetTheListOf2', { message: paramsError }) }}</div>
              <v-checkbox v-model="includeMarkers" :label="tx('export.includeGapAndEventRows')" density="compact" hide-details data-test="export-markers" />
            </div>

            <div v-if="!romraider" class="position-box pa-3">
              <div v-if="!positionShared" class="text-body-2" data-test="export-position-not-shared">{{ tx('trips.positionNotShared') }}</div>
              <v-checkbox v-else v-model="includePosition" :label="tx('export.includeLatitudeAndLongitude')" density="compact" hide-details color="warning" data-test="export-position" />
              <div v-if="positionShared" class="text-caption" :class="includePosition ? 'text-warning' : 'text-medium-emphasis'">
                <v-icon :icon="icons.error" size="14" /> {{ tx('export.theseCanRevealYourHome') }}
                <span v-if="target !== 'all' && !paramsLoading && !hasPositionParams">{{ tx('export.thisRecordingHasNoPosition') }}</span>
              </div>
            </div>

            <div>
              <div class="mb-2" data-test="export-estimate">
                <div v-if="estimating" class="text-caption text-medium-emphasis">
                  <v-progress-circular indeterminate size="14" width="2" class="mr-1" />{{ tx('export.checkingTheNumberOfRows') }}
                </div>
                <div v-else-if="estimateError" class="text-caption text-error">{{ tx('export.cannotCheckTheNumberOf', { message: estimateError }) }}</div>
                <v-alert v-else-if="advice" :type="ADVICE_TYPE[advice.level]" variant="tonal" density="compact" :data-level="advice.level">
                  <div>{{ advice.summary }}</div>
                  <ul v-if="advice.hints.length" class="pl-4 mt-1 text-caption">
                    <li v-for="h in advice.hints" :key="h">{{ h }}</li>
                  </ul>
                </v-alert>
              </div>
              <v-btn v-if="downloadUrl" :href="downloadUrl" download color="primary" variant="flat" size="large" :prepend-icon="icons.export" data-test="export-download">{{ downloadLabel }}</v-btn>
              <v-btn v-else disabled size="large" :prepend-icon="icons.export" data-test="export-download-disabled">{{ downloadLabel }}</v-btn>
              <div v-if="problem" class="text-caption text-error mt-1" data-test="export-problem">{{ problem }}</div>
              <div v-if="!romraider && target !== 'all' && !compress && maxRows !== undefined" class="text-caption text-medium-emphasis mt-2">
                {{ tx('export.oneCsvCanHoldUp', { max: fmtNum(maxRows, 0) }) }}
              </div>
            </div>
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" lg="5">
        <v-card data-test="export-format">
          <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.help" size="small" />{{ tx('export.fileFormat') }}</v-card-title>
          <v-card-text class="text-body-2">
            <ul v-if="romraider" class="pl-4 fmt-list" data-test="export-format-romraider">
              <li>{{ tx('export.eachRowIsOneReading') }} <span class="mono">Time (msec)</span> {{ tx('export.isTheTimeSinceThe') }}</li>
              <li>{{ tx('export.filesAreNamed') }} <span class="mono">{{ tx('export.romraiderlogDateTimeCsv') }}</span>{{ tx('export.startTime') }}</li>
              <li>{{ tx('export.aNewFileStartsWhen') }}</li>
              <li>{{ tx('export.parametersReadInTurnRepeat') }}</li>
              <li>{{ tx('export.theFirstFewRowsBefore') }}</li>
              <li>{{ tx('export.parameterNamesAndUnitsMay') }}</li>
              <li>{{ tx('export.ifTheZipContains') }} <span class="mono">EXPORT_INCOMPLETE.txt</span> {{ tx('export.theExportStoppedPartway') }}</li>
            </ul>
            <ul v-else class="pl-4 fmt-list">
              <li>{{ tx('export.eachRowHoldsOneValue') }}</li>
              <li>{{ tx('export.opensDirectlyInExcelUtf') }}</li>
              <li>{{ tx('export.capturedAtIsTheCapture', { tz: store.displayTz }) }}</li>
              <li>{{ tx('export.ecuGnssAndImuAre') }}</li>
              <li>{{ tx('export.ifTheFileEndsWith') }} <span class="mono">#EXPORT_INCOMPLETE</span> {{ tx('export.lineOrTheZipContains') }} <span class="mono">EXPORT_INCOMPLETE.txt</span>{{ tx('export.theExportStoppedPartway2') }}</li>
            </ul>
            <div v-if="!romraider" class="text-subtitle-2 mt-3 mb-1">{{ tx('export.columns') }}</div>
            <div v-if="!romraider" class="d-flex flex-wrap ga-1">
              <v-chip v-for="c in COLUMNS" :key="c" size="x-small" label variant="outlined" class="mono">{{ c }}</v-chip>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
  </div>
</template>

<style scoped>
.position-box { border: 1px dashed rgba(var(--v-theme-warning), 0.8); border-radius: 6px; }
.fmt-list li { margin-bottom: 6px; }
</style>
