<script setup lang="ts">
// ログカレンダー: month grid -> runs of a local day, plus a date-range search.
// URL state: ?month=YYYY-MM&date=YYYY-MM-DD (shareable / back-button friendly).
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type CalendarDay, type RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { localDate, monthGrid, shiftMonth } from '@/shared/time'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import RunsTable from '@/shared/components/RunsTable.vue'

const route = useRoute()
const router = useRouter()
const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
const WEEK = ['月', '火', '水', '木', '金', '土', '日']
const today = localDate(Date.now(), store.displayTz)

const month = computed(() => { const m = String(route.query.month ?? ''); return MONTH_RE.test(m) ? m : null })
const date = computed(() => { const d = String(route.query.date ?? ''); return DATE_RE.test(d) ? d : null })
const onlyCurrent = ref(false)   // "表示中の区分のみ"
const dataParam = computed(() => (onlyCurrent.value ? store.dataClass : 'all'))

function setQuery(q: Record<string, string | undefined>) {
  router.replace({ query: { ...route.query, ...q } })
}

// ---- month grid
const calLoading = ref(false)
const calError = ref<string | null>(null)
const days = ref<Record<string, CalendarDay>>({})
const cells = computed(() => (month.value ? monthGrid(month.value) : []))
const monthTitle = computed(() => { if (!month.value) return ''; const [y, m] = month.value.split('-'); return `${y}年${Number(m)}月` })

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
  if (onlyCurrent.value && (store.dataClass === 'real' ? x.real_observations : x.synthetic_observations) === 0) return null
  return x
}
function dayClass(d: string) {
  const x = dayOf(d)
  return ['cal-cell', x ? 'cal-' + x.data_class : 'cal-empty', { 'cal-selected': d === date.value, 'cal-today': d === today }]
}
const CLASS_LABEL: Record<string, string> = { real_only: '実測', synthetic_only: '合成のみ', mixed: '実測+合成', no_observations: '観測なし' }
function dayTitle(d: string) {
  const x = dayOf(d)
  return x ? `${d}: run ${x.runs}件・${CLASS_LABEL[x.data_class]}${x.has_gnss ? '・GNSSあり' : ''}${x.gap_records ? `・欠測記録 ${x.gap_records}` : ''}` : `${d}: 記録なし`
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
    const res = await api.runs(store.vehicleId, { from_date: d, to_date: d, data: dataParam.value, limit: 200 })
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
  if (!from.value || !to.value) return '開始日と終了日を入力してください'
  if (to.value < from.value) return '終了日は開始日以降にしてください'
  const n = Math.round((Date.parse(to.value) - Date.parse(from.value)) / 86400000) + 1
  return n > maxDays.value ? `期間は最大 ${maxDays.value} 日です（現在 ${n} 日）` : null
})
async function searchRange() {
  if (!store.vehicleId || rangeProblem.value) return
  rangeLoading.value = true; rangeError.value = null
  try {
    const res = await api.runs(store.vehicleId, { from_date: from.value, to_date: to.value, data: dataParam.value, limit: 200 })
    rangeRuns.value = res.items; rangeTotal.value = res.total; searched.value = `${from.value} 〜 ${to.value}`
  } catch (e) { rangeError.value = (e as Error).message; rangeRuns.value = null } finally { rangeLoading.value = false }
}

onMounted(async () => {
  if (!month.value) {
    // Default: the month of the latest data, else the current month in the display TZ.
    let m = (date.value ?? today).slice(0, 7)
    if (!date.value && store.vehicleId) {
      try { m = (await api.overview(store.vehicleId)).recent_runs[0]?.local_start_date.slice(0, 7) ?? m } catch { /* keep current month */ }
    }
    await router.replace({ query: { ...route.query, month: m } })
  }
})
watch(month, loadMonth, { immediate: true })
watch([date, dataParam], loadDay, { immediate: true })
watch(dataParam, () => { if (rangeRuns.value) searchRange() })
watch(month, (m) => {
  if (!m || from.value) return
  const c = monthGrid(m).filter((x): x is string => !!x)
  from.value = c[0]; to.value = c[c.length - 1]
}, { immediate: true })
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <div class="text-h6">ログカレンダー</div>
      <v-spacer />
      <v-switch v-model="onlyCurrent" color="primary" density="compact" hide-details data-test="cal-only-current"
                :label="'表示中の区分のみ（' + (store.dataClass === 'real' ? '実測' : '合成') + '）'" />
    </div>
    <div class="text-caption text-medium-emphasis mb-3">
      日付は表示タイムゾーン {{ store.displayTz }} の暦日です（保存はUTC）。日付をまたぐ run は開始日・終了日の両方に現れます。
    </div>

    <v-row density="compact">
      <v-col cols="12" lg="5">
        <v-card>
          <div class="d-flex align-center pa-2">
            <v-btn icon size="small" variant="text" aria-label="前の月" :disabled="!month" data-test="cal-prev"
                   @click="setQuery({ month: shiftMonth(month!, -1) })"><v-icon :icon="icons.prev" /></v-btn>
            <div class="text-subtitle-1 font-weight-medium flex-grow-1 text-center" data-test="cal-month">{{ monthTitle }}</div>
            <v-btn icon size="small" variant="text" aria-label="次の月" :disabled="!month" data-test="cal-next"
                   @click="setQuery({ month: shiftMonth(month!, 1) })"><v-icon :icon="icons.next" /></v-btn>
          </div>
          <v-progress-linear v-if="calLoading" indeterminate height="2" />
          <v-card-text class="pt-1">
            <v-alert v-if="calError" type="error" variant="tonal" density="compact" class="mb-2" data-test="state-error">{{ calError }}</v-alert>
            <div class="cal-grid" role="grid" :aria-label="monthTitle">
              <div v-for="(w, i) in WEEK" :key="w" class="cal-head" :class="{ 'text-error': i === 6, 'text-primary': i === 5 }">{{ w }}</div>
              <template v-for="(d, i) in cells" :key="i">
                <div v-if="!d" class="cal-pad" />
                <button v-else type="button" :class="dayClass(d)" :title="dayTitle(d)" :aria-pressed="d === date"
                        :data-test="'cal-day-' + d" :data-class="dayOf(d)?.data_class ?? 'none'" @click="setQuery({ date: d })">
                  <span class="cal-num">{{ Number(d.slice(8)) }}</span>
                  <template v-if="dayOf(d)">
                    <span class="cal-runs">{{ dayOf(d)!.runs }}<small> run</small></span>
                    <span class="cal-marks">
                      <span class="cal-tag">{{ dayOf(d)!.data_class === 'real_only' ? '実' : dayOf(d)!.data_class === 'synthetic_only' ? '合' : dayOf(d)!.data_class === 'mixed' ? '実+合' : '—' }}</span>
                      <v-icon v-if="dayOf(d)!.has_gnss" :icon="icons.trips" size="12" aria-label="GNSSあり" />
                      <span v-if="dayOf(d)!.gap_records" class="cal-gap" aria-label="欠測記録あり">!</span>
                    </span>
                  </template>
                </button>
              </template>
            </div>
            <div class="d-flex flex-wrap align-center ga-2 mt-3 text-caption">
              <span class="legend cal-real_only">実</span>実測のみ
              <span class="legend cal-synthetic_only">合</span>合成のみ
              <span class="legend cal-mixed">実+合</span>両方あり
              <span class="d-inline-flex align-center ga-1"><v-icon :icon="icons.trips" size="14" />GNSSあり</span>
              <span class="d-inline-flex align-center ga-1"><span class="cal-gap">!</span>欠測記録あり</span>
              <span class="text-medium-emphasis">無地＝記録なし</span>
            </div>
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" lg="7">
        <v-card class="h-100" data-test="cal-range">
          <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.search" size="small" />期間で検索</v-card-title>
          <v-card-text>
            <div class="d-flex flex-wrap align-center ga-2">
              <v-text-field v-model="from" type="date" label="開始日" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="range-from" />
              <v-text-field v-model="to" type="date" label="終了日" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="range-to" />
              <v-btn color="primary" :prepend-icon="icons.search" :disabled="!!rangeProblem" :loading="rangeLoading" data-test="range-search" @click="searchRange">検索</v-btn>
              <span class="text-caption" :class="rangeProblem ? 'text-error' : 'text-medium-emphasis'">{{ rangeProblem ?? `最大 ${maxDays} 日・${store.displayTz} の暦日` }}</span>
            </div>
            <div class="text-caption text-medium-emphasis mt-3">
              指定した期間（両端の日を含む）に記録のある run を一覧します。結果はこのページの下部に表示します。
              日をまたぐ run は、開始日・終了日のどちらかが期間に入っていれば含まれます。
            </div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12">
        <v-card data-test="cal-day-runs">
          <v-card-title class="text-subtitle-1 d-flex align-center flex-wrap ga-2">
            <template v-if="date">{{ date }} の run<span class="text-caption text-medium-emphasis">（{{ dayRuns.length }}件）</span></template>
            <template v-else>日付を選択してください</template>
            <v-spacer />
            <v-btn v-if="date" size="small" variant="text" :prepend-icon="icons.trips" :to="{ path: '/trips', query: { date } }">この日の走行履歴</v-btn>
          </v-card-title>
          <v-card-text v-if="!date" class="text-medium-emphasis">カレンダーの日付を押すと、その日（{{ store.displayTz }}）に記録された run を一覧します。</v-card-text>
          <template v-else>
            <StateBlock :loading="dayLoading" :error="dayError" :empty="!dayRuns.length"
                        :empty-text="onlyCurrent ? 'この日に該当区分の run はありません（「表示中の区分のみ」を外すと全区分を表示します）' : 'この日に記録された run はありません'">
              <RunsTable :items="dayRuns" />
            </StateBlock>
          </template>
        </v-card>
      </v-col>

      <v-col v-if="rangeLoading || rangeError || rangeRuns" cols="12">
        <v-card data-test="cal-range-results">
          <v-card-title class="text-subtitle-1">期間検索の結果<span class="text-caption text-medium-emphasis ml-2">{{ searched }}</span></v-card-title>
            <StateBlock :loading="rangeLoading" :error="rangeError" :empty="!rangeRuns?.length" empty-text="この期間に run はありません">
              <div class="px-4 pb-1 text-caption text-medium-emphasis d-flex align-center ga-2">
                {{ rangeTotal }}件<span v-if="rangeTotal > (rangeRuns?.length ?? 0)">（先頭 {{ rangeRuns?.length }} 件を表示。期間を絞ってください）</span>
                <DataClassChip v-if="onlyCurrent" :value="store.dataClass" size="x-small" />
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
.cal-marks { display: flex; align-items: center; gap: 3px; margin-top: auto; font-size: 0.68rem; white-space: nowrap; }
.cal-real_only { background: rgba(var(--v-theme-real), 0.16); border-color: rgba(var(--v-theme-real), 0.7); }
.cal-synthetic_only { background: rgba(var(--v-theme-synthetic), 0.14); border-color: rgba(var(--v-theme-synthetic), 0.7); border-style: dashed; }
.cal-mixed { background: linear-gradient(135deg, rgba(var(--v-theme-real), 0.2) 50%, rgba(var(--v-theme-synthetic), 0.2) 50%); border-color: rgba(var(--v-theme-warning), 0.9); }
.cal-no_observations { background: rgba(var(--v-theme-on-surface), 0.06); }
.cal-selected { outline: 2px solid rgb(var(--v-theme-primary)); outline-offset: -1px; }
.cal-gap { display: inline-block; min-width: 13px; text-align: center; border-radius: 7px; font-weight: 700; font-size: 0.65rem; line-height: 13px;
  background: rgb(var(--v-theme-warning)); color: rgb(var(--v-theme-on-warning)); }
.legend { display: inline-block; padding: 0 6px; border-radius: 4px; border: 1px solid; }
@media (max-width: 480px) { .cal-cell { min-height: 54px; padding: 2px 3px; } .cal-runs small { display: none; } }
</style>
