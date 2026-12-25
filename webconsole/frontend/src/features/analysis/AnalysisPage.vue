<script setup lang="ts">
// 解析ワークスペース. All state that defines "what is shown" lives in the URL query:
//   ?run=ID | ?from=ISO&to=ISO (UTC), &params=P8,P25, &preset=engine, &basis=captured|received
// (run + from/to = a zoomed part of that run.)
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type Parameter, type RunItem, type Series, type SeriesResponse } from '@/shared/api'
import { runListData, store } from '@/shared/store'
import { PRESETS, resolvePreset } from '@/features/analysis/presets'
import { fmtDateTime, fmtNum, fmtTime, localDate } from '@/shared/time'
import { icons } from '@/shared/icons'
import { addDays, isDate, localInputToUtcIso, utcToLocalInput } from '@/shared/datetime'
import { SERIES_COLORS, seriesKey, type Layout } from '@/features/analysis/seriesChart'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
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
    runs.value = (await api.runs(vid, { ...range, data: runListData(), limit: 200 })).items
  } catch (e) { runsError.value = (e as Error).message; runs.value = [] } finally { runsLoading.value = false }
}
watch(runsDate, loadRuns, { immediate: true })

const runItems = computed(() => {
  const items = runs.value.map((r) => ({ title: runTitle(r, store.displayTz), value: r.run_id }))
  if (q.value.run && !items.some((i) => i.value === q.value.run)) items.unshift({ title: `${q.value.run.slice(0, 8)}…（一覧の期間外）`, value: q.value.run })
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
  if (!f || !t) { rangeError.value = '開始と終了の日時を入力してください'; return }
  const span = Date.parse(t) - Date.parse(f)
  if (span <= 0) { rangeError.value = '終了は開始より後にしてください'; return }
  if (span > maxSpanH.value * 3600_000) { rangeError.value = `時間範囲は最大 ${maxSpanH.value} 時間です`; return }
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
    sub: `${p.unit_conflict ? p.units_seen.map((u) => u ?? '単位なし').join(' / ') + '（単位が複数）' : p.unit ?? '単位なし'} ・ ${p.sensor_kind}`,
  }))
  for (const id of q.value.params) if (!items.some((i) => i.value === id)) items.push({ value: id, title: id, sub: 'この記録にはありません' })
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
      parameter_ids: q.value.params, data: store.dataClass, run_id: q.value.run, from: q.value.from, to: q.value.to, time_basis: q.value.basis,
    })
    if (my === seq) resp.value = r
  } catch (e) {
    if (my === seq) { error.value = (e as Error).message; resp.value = null }
  } finally { if (my === seq) loading.value = false }
}
watch(() => [q.value.run, q.value.from, q.value.to, q.value.params.join(','), q.value.basis, store.dataClass], load, { immediate: true })

const emptyText = computed(() => {
  if (!hasTarget.value) return '記録または時間範囲を選んでください'
  if (!q.value.params.length) return activePreset.value && !paramsLoading.value ? 'この記録には、このプリセットの項目がありません' : '表示する項目を選んでください'
  if (resp.value?.notes.includes('empty_run')) return 'この記録にはデータがありません'
  return 'この範囲にデータがありません'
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
const latestRun = computed(() => runs.value.find((r) => r.ecu_observations > 0 && r.data_class === (store.dataClass === 'real' ? 'real_only' : 'synthetic_only')) ?? null)
function showLatest() {
  if (!latestRun.value) return
  mode.value = 'run'
  patch({ run: latestRun.value.run_id, from: undefined, to: undefined, ...(q.value.params.length || q.value.preset ? {} : { preset: 'engine' }) })
}
const MISSING: Record<string, string> = { not_defined: '計測していません', no_values_in_range: 'この範囲にデータなし' }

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
          <span class="text-subtitle-2">対象</span>
          <v-btn-toggle :model-value="mode" mandatory density="compact" variant="outlined" @update:model-value="setMode">
            <v-btn value="run" size="small" data-test="mode-run">記録</v-btn>
            <v-btn value="range" size="small" data-test="mode-range">時間範囲</v-btn>
          </v-btn-toggle>
        </div>

        <v-row v-if="mode === 'run'" density="compact">
          <v-col cols="12" md="8">
            <v-autocomplete :model-value="q.run ?? null" :items="runItems" :loading="runsLoading" label="記録を選ぶ"
                            :hint="runsDate ? `${runsDate} の記録` : `直近 ${limits.runs_max_days ?? 92} 日の記録（新しい順）`" persistent-hint
                            :error-messages="runsError ?? undefined" no-data-text="この期間の記録はありません"
                            density="compact" variant="outlined" clearable data-test="run-select" @update:model-value="pickRun" />
          </v-col>
          <v-col cols="12" md="4">
            <v-text-field v-model="runsDate" type="date" label="日付で絞り込む" density="compact" variant="outlined" clearable
                          hide-details data-test="run-date" />
          </v-col>
        </v-row>
        <v-row v-else density="compact">
          <v-col cols="12" sm="5">
            <v-text-field v-model="fromLocal" type="datetime-local" step="1" :label="'開始'" density="compact" variant="outlined" hide-details data-test="range-from" />
          </v-col>
          <v-col cols="12" sm="5">
            <v-text-field v-model="toLocal" type="datetime-local" step="1" :label="'終了'" density="compact" variant="outlined" hide-details data-test="range-to" />
          </v-col>
          <v-col cols="12" sm="2"><v-btn block color="primary" data-test="range-apply" @click="applyRange">適用</v-btn></v-col>
          <v-col cols="12" class="text-caption" :class="rangeError ? 'text-error' : 'text-medium-emphasis'">
            {{ rangeError ?? `最大 ${maxSpanH} 時間` }}
          </v-col>
        </v-row>
        <div v-if="partialRun" class="d-flex flex-wrap align-center ga-2 text-body-2">
          <v-chip size="small" color="info" variant="tonal" label>記録の一部を表示中</v-chip>
          <span>{{ fmtDateTime(resp?.window?.from ?? q.from, store.displayTz) }} – {{ fmtTime(resp?.window?.to ?? q.to, store.displayTz) }}</span>
          <v-btn size="small" data-test="zoom-reset" @click="patch({ from: undefined, to: undefined })">全体に戻す</v-btn>
        </div>

        <v-divider />

        <div>
          <div class="text-subtitle-2 mb-1">項目</div>
          <div class="d-flex flex-wrap ga-2 mb-2">
            <v-btn v-for="p in PRESETS" :key="p.key" size="small" :title="p.description" :data-test="'preset-' + p.key"
                   :color="q.preset === p.key ? 'primary' : undefined" :variant="q.preset === p.key ? 'flat' : 'tonal'" @click="setPreset(p.key)">
              {{ p.title }}
            </v-btn>
            <v-btn size="small" data-test="preset-custom" :color="!q.preset ? 'primary' : undefined" :variant="!q.preset ? 'flat' : 'tonal'"
                   @click="setPreset(null)">カスタム</v-btn>
            <UserPresetMenu :current="{ parameter_ids: q.params }" @apply="applyUserPreset" />
          </div>
          <div v-if="userPresetMissing.length" class="text-caption text-medium-emphasis mb-1" data-test="user-preset-missing">
            この記録にない項目：{{ userPresetMissing.join('、') }}
          </div>
          <v-autocomplete :model-value="q.params" :items="paramItems" :loading="paramsLoading" multiple chips closable-chips
                          label="項目を検索（ID・名称）" density="compact" variant="outlined" :prepend-inner-icon="icons.search"
                          :error-messages="paramsError ?? (tooMany ? `一度に表示できるのは最大 ${maxParams} 項目です` : undefined)"
                          :hint="`最大 ${maxParams} 項目`"
                          persistent-hint no-data-text="該当する項目がありません" data-test="param-select" @update:model-value="setParams">
            <template #item="{ props: ip, item }">
              <v-list-item v-bind="ip" :subtitle="item.sub" />
            </template>
          </v-autocomplete>

          <div v-if="activePreset" class="mt-2" data-test="preset-items">
            <div class="text-caption text-medium-emphasis mb-1">{{ activePreset.title }}：{{ activePreset.description }}</div>
            <!-- found items are already shown as chips in the field above -->
            <div v-if="missingItems.length" class="text-caption text-medium-emphasis" data-test="preset-item-missing">
              この記録にない項目：{{ missingItems.join('、') }}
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
          <DataClassChip :value="resp?.data ?? store.dataClass" />
          <v-chip v-if="downsampled.length" size="small" color="warning" variant="tonal" label data-test="downsampled-badge"
                  :title="downsampled.map((s) => `${s.parameter_id}: 元データ ${s.raw_count} 点`).join(' / ')">
            間引き表示（元データ {{ fmtNum(Math.max(...downsampled.map((s) => s.raw_count)), 0) }} 点）
          </v-chip>
          <v-spacer />
          <v-btn-toggle :model-value="q.basis" mandatory density="compact" variant="outlined" data-test="basis"
                        @update:model-value="(v: string) => patch({ basis: v === 'received' ? 'received' : undefined })">
            <v-btn value="captured" size="small">取得時刻</v-btn>
            <v-btn value="received" size="small">受信時刻</v-btn>
          </v-btn-toggle>
          <v-btn-toggle v-model="layout" mandatory density="compact" variant="outlined" data-test="layout">
            <v-btn value="overlay" size="small" title="単位ごとの軸で重ねる">重ねる</v-btn>
            <v-btn value="stack" size="small" title="項目ごとに縦に並べる">縦に並べる</v-btn>
          </v-btn-toggle>
        </div>
        <div v-if="hasPoints && layout === 'overlay' && shownLayout === 'stack'" class="text-caption text-medium-emphasis mb-2">単位の種類が多いため、縦に並べて表示しています。</div>

        <v-btn v-if="!hasTarget && latestRun" color="primary" :prepend-icon="icons.analysis" class="my-1" data-test="show-latest" @click="showLatest">
          最新の記録を表示（{{ fmtDateTime(latestRun.first_captured_at, store.displayTz, false) }}）
        </v-btn>
        <StateBlock :loading="loading" :error="error" :empty="!hasPoints && !(resp && resp.series.length)" :empty-text="emptyText">
          <template v-if="resp">
            <v-alert v-if="!hasPoints" type="info" variant="tonal" class="my-2" data-test="state-empty">{{ emptyText }}</v-alert>
            <template v-else>
              <SeriesChart :series="resp.series" :markers="resp.markers" :layout="layout" :tz="store.displayTz"
                           @zoom="(z) => (zoom = z)" @layout="(l) => (shownLayout = l)" />
              <div class="d-flex flex-wrap align-center ga-2 mt-1 text-caption text-medium-emphasis">
                <v-btn size="small" :prepend-icon="icons.refresh" :disabled="!zoom || q.basis === 'received'" data-test="refetch-zoom" @click="refetchZoom">
                  この範囲を再取得
                </v-btn>
                <span v-if="zoom">{{ fmtTime(zoom[0], store.displayTz) }} – {{ fmtTime(zoom[1], store.displayTz) }}を細かく表示します</span>
                <span v-else>ドラッグ・ホイール・下のスライダーで拡大と移動ができます。線の切れ目は欠測、縦の破線は欠測やイベントの発生時刻です。</span>
                <span v-if="zoom && q.basis === 'received'">再取得は「取得時刻」の表示で使えます。</span>
              </div>
            </template>
          </template>
        </StateBlock>
      </v-card-text>
    </v-card>

    <v-card v-if="resp && resp.series.length && !loading && !error">
      <v-card-text>
        <div class="text-subtitle-2 mb-2">統計</div>
        <v-alert v-for="pid in conflicts" :key="pid" type="warning" variant="tonal" density="compact" class="mb-2 text-body-2" data-test="unit-conflict">
          <span class="mono">{{ pid }}</span> は記録によって単位が異なるため、単位ごとに分けて表示しています。
        </v-alert>
        <v-table density="compact" class="stats-table" data-test="analysis-stats">
          <thead>
            <tr>
              <th>項目</th><th>ID</th><th>単位</th><th>種別</th><th class="text-right">件数</th><th class="text-right">欠測</th>
              <th class="text-right">最小</th><th class="text-right">最大</th><th class="text-right">平均</th><th>最初</th><th>最後</th><th>表示点</th>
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
                  {{ fmtNum(shownPoints(s), 0) }}<span v-if="s.downsampled" class="text-warning" :title="`元データ ${fmtNum(s.raw_count, 0)} 点`">（間引き）</span>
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
