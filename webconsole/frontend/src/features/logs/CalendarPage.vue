<script setup lang="ts">
// ログカレンダー: month grid -> runs of a local day, plus a date-range search.
// URL state: ?month=YYYY-MM&date=YYYY-MM-DD (shareable / back-button friendly).
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { REAL, api, type CalendarDay, type RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { localDate, monthGrid, shiftMonth } from '@/shared/time'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import RunsTable from '@/shared/components/RunsTable.vue'

const route = useRoute()
const router = useRouter()
const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
const WEEK = [tx('logs.mon'), tx('logs.tue'), tx('logs.wed'), tx('logs.thu'), tx('logs.fri'), tx('logs.sat'), tx('logs.sun')]
const today = localDate(Date.now(), store.displayTz)

const month = computed(() => { const m = String(route.query.month ?? ''); return MONTH_RE.test(m) ? m : null })
const date = computed(() => { const d = String(route.query.date ?? ''); return DATE_RE.test(d) ? d : null })

function setQuery(q: Record<string, string | undefined>) {
  router.replace({ query: { ...route.query, ...q } })
}

// ---- month grid
const calLoading = ref(false)
const calError = ref<string | null>(null)
const days = ref<Record<string, CalendarDay>>({})
const cells = computed(() => (month.value ? monthGrid(month.value) : []))
const monthTitle = computed(() => { if (!month.value) return ''; const [y, m] = month.value.split('-'); return tx('logs.monthTitle', { y, m: Number(m) }) })

async function loadMonth() {
  if (!store.vehicleId || !month.value) return
  const m = month.value
  calLoading.value = true; calError.value = null
  try {
    const res = await api.calendar(store.vehicleId, m)
    if (m !== month.value) return
    days.value = Object.fromEntries(res.days.map((d) => [d.date, d]))
  } catch (e) { calError.value = (e as Error).message; days.value = {} } finally { calLoading.value = false }
}

/** Day info as displayed (null = shown as empty). */
function dayOf(d: string): CalendarDay | null {
  const x = days.value[d]
  if (!x || x.runs === 0) return null
  // A day with synthetic data only is empty, a day with both counts as a real one.
  if (x.data_class === 'synthetic_only') return null
  const gaps = x.gap_records - x.synthetic_gap_records
  if (x.data_class === 'no_observations' && gaps === 0) return null
  return { ...x, gap_records: gaps, data_class: x.data_class === 'mixed' ? 'real_only' : x.data_class }
}
function dayClass(d: string) {
  const x = dayOf(d)
  return ['cal-cell', x ? 'cal-' + x.data_class : 'cal-empty', { 'cal-selected': d === date.value, 'cal-today': d === today }]
}
/** The number of a day with both kinds also counts synthetic runs, so it is not shown. */
const runCount = (d: string) => (days.value[d]?.data_class === 'mixed' ? null : dayOf(d)?.runs ?? null)
function dayTitle(d: string) {
  const x = dayOf(d)
  return x ? [tx('logs.recordings', { date: d, count: runCount(d) === null ? tx('logs.someRecordings') : tx('logs.joinCount', { count: runCount(d) }) }), x.has_gnss && tx('logs.gnss'), x.gap_records && tx('logs.gaps', { count: x.gap_records })].filter(Boolean).join(tx('logs.separator')) : tx('logs.noRecordings', { date: d })
}

// ---- runs of the selected day
const dayLoading = ref(false)
const dayError = ref<string | null>(null)
const dayRuns = ref<RunItem[]>([])
async function loadDay() {
  dayRuns.value = []; dayError.value = null
  if (!store.vehicleId || !date.value) return
  const d = date.value
  dayLoading.value = true
  try {
    const res = await api.runs(store.vehicleId, { from_date: d, to_date: d, data: REAL, limit: 200 })
    if (d === date.value) dayRuns.value = res.items
  } catch (e) { dayError.value = (e as Error).message } finally { dayLoading.value = false }
}

// ---- range search
const maxDays = computed(() => store.status?.limits.runs_max_days ?? 92)
const from = ref('')
const to = ref('')
const rangeLoading = ref(false)
const rangeError = ref<string | null>(null)
const rangeRuns = ref<RunItem[] | null>(null)
const rangeTotal = ref(0)
const searched = ref('')
const rangeProblem = computed(() => {
  if (!from.value || !to.value) return tx('common.enterTheStartAndEnd')
  if (to.value < from.value) return tx('common.theEndDateMustBe')
  const n = Math.round((Date.parse(to.value) - Date.parse(from.value)) / 86400000) + 1
  return n > maxDays.value ? tx('common.thePeriodCanBeUp', { max: maxDays.value, days: n }) : null
})
async function searchRange() {
  if (!store.vehicleId || rangeProblem.value) return
  rangeLoading.value = true; rangeError.value = null
  try {
    const res = await api.runs(store.vehicleId, { from_date: from.value, to_date: to.value, data: REAL, limit: 200 })
    rangeRuns.value = res.items; rangeTotal.value = res.total; searched.value = tx('logs.joinFromTo', { from: from.value, to: to.value })
  } catch (e) { rangeError.value = (e as Error).message; rangeRuns.value = null } finally { rangeLoading.value = false }
}

onMounted(async () => {
  if (!month.value) {
    // Default: the day of the latest run, else the current month in the display TZ.
    let d: string | undefined = date.value ?? undefined
    if (!d && store.vehicleId) {
      try { d = (await api.overview(store.vehicleId)).recent_runs.find((r) => r.data_class !== 'synthetic_only')?.local_start_date } catch { /* keep current month */ }
    }
    await router.replace({ query: { ...route.query, month: (d ?? today).slice(0, 7), ...(d ? { date: d } : {}) } })
  }
})
watch(month, loadMonth, { immediate: true })
watch(date, loadDay, { immediate: true })
watch(month, (m) => {
  if (!m || from.value) return
  const c = monthGrid(m).filter((x): x is string => !!x)
  from.value = c[0]; to.value = c[c.length - 1]
}, { immediate: true })
</script>

<template>
  <div>
    <v-row density="compact">
      <v-col cols="12" lg="5">
        <v-card>
          <div class="d-flex align-center pa-2">
            <v-btn icon size="small" variant="text" :aria-label="tx('logs.previousMonth')" :disabled="!month" data-test="cal-prev"
                   @click="setQuery({ month: shiftMonth(month!, -1) })"><v-icon :icon="icons.prev" /></v-btn>
            <div class="text-subtitle-1 font-weight-medium flex-grow-1 text-center" data-test="cal-month">{{ monthTitle }}</div>
            <v-btn icon size="small" variant="text" :aria-label="tx('logs.nextMonth')" :disabled="!month" data-test="cal-next"
                   @click="setQuery({ month: shiftMonth(month!, 1) })"><v-icon :icon="icons.next" /></v-btn>
          </div>
          <v-progress-linear v-if="calLoading" indeterminate height="2" />
          <v-card-text class="pt-1">
            <v-alert v-if="calError" type="error" variant="tonal" density="compact" class="mb-2" data-test="state-error">{{ calError }}</v-alert>
            <div class="cal-grid" role="grid" :aria-label="monthTitle">
              <div v-for="(w, i) in WEEK" :key="w" class="cal-head" :class="{ 'text-error': i === 6, 'text-info': i === 5 }">{{ w }}</div>
              <template v-for="(d, i) in cells" :key="i">
                <div v-if="!d" class="cal-pad" />
                <button v-else type="button" :class="dayClass(d)" :title="dayTitle(d)" :aria-pressed="d === date"
                        :data-test="'cal-day-' + d" :data-class="dayOf(d)?.data_class ?? 'none'" @click="setQuery({ date: d })">
                  <span class="cal-num">{{ Number(d.slice(8)) }}</span>
                  <template v-if="dayOf(d)">
                    <span class="cal-runs"><template v-if="runCount(d) !== null">{{ runCount(d) }}<small class="cal-unit"> {{ tx('logs.rec') }}</small></template><small v-else>{{ tx('logs.hasRecordings') }}</small></span>
                    <span class="cal-marks">
                      <v-icon v-if="dayOf(d)!.has_gnss" :icon="icons.trips" size="12" :aria-label="tx('logs.gnss')" />
                      <span v-if="dayOf(d)!.gap_records" class="cal-gap" :aria-label="tx('logs.gaps2')">!</span>
                    </span>
                  </template>
                </button>
              </template>
            </div>
            <div class="d-flex flex-wrap align-center ga-2 mt-3 text-caption">
              <span class="d-inline-flex align-center ga-1"><v-icon :icon="icons.trips" size="14" />{{ tx('logs.gnss') }}</span>
              <span class="d-inline-flex align-center ga-1"><span class="cal-gap">!</span>{{ tx('logs.gaps2') }}</span>
            </div>
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" lg="7">
        <v-card class="h-100" data-test="cal-day-runs">
          <v-card-title class="text-subtitle-1 d-flex align-center flex-wrap ga-2">
            <template v-if="date">{{ tx('common.recordingsOn', { date }) }}<span class="text-caption text-medium-emphasis">{{ tx('logs.joinCount2', { count: dayRuns.length }) }}</span></template>
            <template v-else>{{ tx('logs.selectADate') }}</template>
            <v-spacer />
            <v-btn v-if="date" size="small" variant="text" :prepend-icon="icons.trips" :to="{ path: '/trips', query: { date } }">{{ tx('logs.tripsOnThisDay') }}</v-btn>
          </v-card-title>
          <v-card-text v-if="!date" class="text-medium-emphasis">{{ tx('logs.selectADateInThe') }}</v-card-text>
          <template v-else>
            <StateBlock :loading="dayLoading" :error="dayError" :empty="!dayRuns.length" :empty-text="tx('common.noRecordingsOnThisDay')">
              <RunsTable :items="dayRuns" cards />
            </StateBlock>
          </template>
        </v-card>
      </v-col>

      <v-col cols="12">
        <v-card data-test="cal-range">
          <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.search" size="small" />{{ tx('logs.searchByPeriod') }}</v-card-title>
          <v-card-text>
            <div class="d-flex flex-wrap align-center ga-2">
              <v-text-field v-model="from" type="date" :label="tx('common.startDate')" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="range-from" />
              <v-text-field v-model="to" type="date" :label="tx('common.endDate')" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="range-to" />
              <v-btn color="primary" variant="flat" :prepend-icon="icons.search" :disabled="!!rangeProblem" :loading="rangeLoading" data-test="range-search" @click="searchRange">{{ tx('logs.search') }}</v-btn>
              <span class="text-caption" :class="rangeProblem ? 'text-error' : 'text-medium-emphasis'">{{ rangeProblem ?? tx('common.upToDays', { max: maxDays }) }}</span>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col v-if="rangeLoading || rangeError || rangeRuns" cols="12">
        <v-card data-test="cal-range-results">
          <v-card-title class="text-subtitle-1">{{ tx('logs.searchResults') }}<span class="text-caption text-medium-emphasis ml-2">{{ searched }}</span></v-card-title>
            <StateBlock :loading="rangeLoading" :error="rangeError" :empty="!rangeRuns?.length" :empty-text="tx('common.noRecordingsInThisPeriod')">
              <div class="px-4 pb-1 text-caption text-medium-emphasis d-flex align-center ga-2">
                {{ tx('logs.recordings2', { count: rangeTotal }) }}<span v-if="rangeTotal > (rangeRuns?.length ?? 0)">{{ tx('logs.showingTheFirstNarrowThe', { count: rangeRuns?.length }) }}</span>
              </div>
              <RunsTable :items="rangeRuns ?? []" />
            </StateBlock>
        </v-card>
      </v-col>
    </v-row>
  </div>
</template>

<style scoped>
.cal-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.cal-head { text-align: center; font-size: 0.75rem; padding: 2px 0; opacity: 0.8; }
.cal-cell {
  position: relative; min-height: 62px; padding: 3px 5px; text-align: left; cursor: pointer; color: inherit; font: inherit;
  display: flex; flex-direction: column; border-radius: 6px; background: transparent;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.cal-cell:hover, .cal-cell:focus-visible { outline: 2px solid rgba(var(--v-theme-primary), 0.6); outline-offset: -1px; }
.cal-num { font-size: 0.8rem; }
.cal-empty .cal-num { opacity: 0.45; }
.cal-today .cal-num { font-weight: 700; text-decoration: underline; }
.cal-runs { font-size: 1rem; font-weight: 600; line-height: 1.2; }
.cal-runs small { font-size: 0.65rem; font-weight: 400; opacity: 0.8; }
.cal-cell .cal-gap { position: absolute; top: 4px; right: 4px; }
.cal-marks { display: flex; align-items: center; gap: 3px; margin-top: auto; font-size: 0.68rem; white-space: nowrap; }
.cal-real_only { background: rgba(var(--v-theme-real), 0.16); border-color: rgba(var(--v-theme-real), 0.7); }
.cal-no_observations { background: rgba(var(--v-theme-on-surface), 0.06); }
.cal-selected { outline: 2px solid rgb(var(--v-theme-primary)); outline-offset: -1px; }
.cal-gap { display: inline-block; min-width: 13px; text-align: center; border-radius: 7px; font-weight: 700; font-size: 0.65rem; line-height: 13px;
  background: rgb(var(--v-theme-warning)); color: rgb(var(--v-theme-on-warning)); }
@media (max-width: 480px) { .cal-cell { min-height: 54px; padding: 2px 3px; } .cal-unit { display: none; } .cal-marks { font-size: 0.6rem; gap: 2px; } }
</style>
