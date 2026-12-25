<script setup lang="ts">
// 比較・統計: the same parameters across up to 4 runs / days, side by side.
//   ?targets=run:ID,day:YYYY-MM-DD &params=P8,P25 &overlay=1
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useTheme } from 'vuetify'
import { REAL, api, type Series } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtNum } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import TargetPicker from './TargetPicker.vue'
import UserPresetMenu from './UserPresetMenu.vue'
import { VChart } from './charts'
import { PRESETS, resolvePreset } from './presets'
import { analysisApi, MISSING_LABEL, type CompareResponse, type CompareRow, type ValueStats } from './analysisApi'
import { buildOverlay } from './compareChart'
import { TARGET_COLORS } from './targets'
import { one, useAnalysisQuery, useParameters } from './useAnalysisQuery'
import { resolveUserPreset, type UserPreset } from './userPresets'

const theme = useTheme()
const { route, targets, patch, setTargets } = useAnalysisQuery()
const { params: catalog, items: paramItems, loading: paramsLoading, error: paramsError, ids: available } = useParameters()
const maxParams = computed(() => store.status?.limits?.series_max_params ?? 8)
const pids = computed(() => (one(route.query.params) ?? '').split(',').filter(Boolean).slice(0, maxParams.value))
const overlay = computed(() => route.query.overlay === '1')
const presetNote = ref<string | null>(null)

function setParams(ids: string[]) { presetNote.value = null; patch({ params: ids.slice(0, maxParams.value).join(',') || undefined }) }
function applyBuiltin(key: string) {
  const preset = PRESETS.find((p) => p.key === key)!
  const r = resolvePreset(preset, catalog.value)
  const ids = [...new Set(r.flatMap((x) => (x.parameter ? [x.parameter.parameter_id] : [])))]
  const miss = r.filter((x) => !x.parameter).map((x) => x.label)
  presetNote.value = miss.length ? tx('analysis.notAvailable', { names: miss.join(tx('common.separator')) }) : null
  patch({ params: ids.slice(0, maxParams.value).join(',') || undefined })
}
function applyUser(p: UserPreset) {
  const r = resolveUserPreset(p, available.value)
  presetNote.value = r.missing.length ? tx('analysis.notAvailable', { names: r.missing.join(tx('common.separator')) }) : null
  patch({ params: r.found.slice(0, maxParams.value).join(',') || undefined })
}

// ---- statistics ---------------------------------------------------------------
const resp = ref<CompareResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let seq = 0
async function load() {
  const my = ++seq
  const vid = store.vehicleId
  if (!vid || !targets.value.length || !pids.value.length) { resp.value = null; error.value = null; return }
  loading.value = true; error.value = null
  try {
    const r = await analysisApi.compare(vid, { targets: targets.value.map((t) => t.token), parameter_ids: pids.value, data: REAL, tz: store.displayTz })
    if (my === seq) resp.value = r
  } catch (e) { if (my === seq) { error.value = (e as Error).message; resp.value = null } } finally { if (my === seq) loading.value = false }
}
watch(() => [targets.value.map((t) => t.token).join(','), pids.value.join(','), store.vehicleId], load, { immediate: true })

const METRICS: { key: keyof ValueStats; label: string; digits: number; delta?: boolean }[] = [
  { key: 'count', label: tx('common.count'), digits: 0 }, { key: 'missing_count', label: tx('common.missing'), digits: 0 },
  { key: 'min', label: tx('analysis.min'), digits: 3 }, { key: 'p05', label: tx('analysis.n5thPct'), digits: 3 }, { key: 'median', label: tx('analysis.median'), digits: 3, delta: true },
  { key: 'mean', label: tx('analysis.mean'), digits: 3, delta: true }, { key: 'p95', label: tx('analysis.n95thPct'), digits: 3, delta: true },
  { key: 'max', label: tx('common.max'), digits: 3 }, { key: 'stddev', label: tx('analysis.stdDev'), digits: 3 },
]
const conflicts = computed(() => (resp.value?.notes ?? []).filter((n) => n.startsWith('unit_conflict:')).map((n) => n.slice(14)))
const cellValue = (row: CompareRow, i: number, key: keyof ValueStats) => {
  const st = row.by_target[i]?.stats
  return st ? (st[key] as number | null) : null
}
function delta(row: CompareRow, i: number, key: keyof ValueStats): string {
  if (i === 0) return ''
  const a = cellValue(row, 0, key), b = cellValue(row, i, key)
  if (a === null || b === null) return ''
  const d = b - a
  return `${d >= 0 ? '+' : ''}${fmtNum(d, 3)}`
}

// ---- elapsed-time overlay (series per target) ---------------------------------------
const overlaySeries = ref<Record<string, Series[]>>({})
const overlayLoading = ref(false)
const overlayError = ref<string | null>(null)
const OVERLAY_ROWS = 4
let oseq = 0
async function loadOverlay() {
  const my = ++oseq
  overlaySeries.value = {}; overlayError.value = null; overlayLoading.value = false
  const vid = store.vehicleId
  if (!overlay.value || !vid || !resp.value) return
  const ids = [...new Set(resp.value.rows.filter((r) => r.unit !== null || r.name !== null).map((r) => r.parameter_id))].slice(0, OVERLAY_ROWS)
  if (!ids.length) return
  overlayLoading.value = true
  try {
    const out: Record<string, Series[]> = {}
    await Promise.all(resp.value.targets.map(async (t) => {
      if (!t.window) return
      const r = await api.series(vid, {
        parameter_ids: ids, data: resp.value!.data, max_points: 1500,
        ...(t.run_id ? { run_id: t.run_id } : { from: t.window.from, to: t.window.to }),
      })
      out[t.key] = r.series
    }))
    if (my === oseq) overlaySeries.value = out
  } catch (e) { if (my === oseq) overlayError.value = (e as Error).message } finally { if (my === oseq) overlayLoading.value = false }
}
watch([resp, overlay], loadOverlay)
const overlayCharts = computed(() => {
  if (!resp.value || !overlay.value) return []
  return resp.value.rows.filter((r) => r.missing_reason === null).slice(0, OVERLAY_ROWS).map((row) => ({
    key: `${row.parameter_id}|${row.unit}`,
    option: buildOverlay(`${row.name ?? row.parameter_id} (${row.parameter_id})`, row.unit,
      resp.value!.targets.map((t, i) => ({
        label: `${i + 1}. ${t.label}`, color: TARGET_COLORS[i % TARGET_COLORS.length], startMs: t.window ? Date.parse(t.window.from) : 0,
        series: overlaySeries.value[t.key]?.find((s) => s.parameter_id === row.parameter_id && s.unit === row.unit) ?? null,
      })), theme.current.value.dark),
    downsampled: Object.values(overlaySeries.value).some((ss) => ss.some((s) => s.parameter_id === row.parameter_id && s.downsampled)),
  }))
})
const emptyText = computed(() => (!targets.value.length ? tx('analysis.addRecordingsOrDaysTo') : tx('analysis.selectParametersToCompare')))
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card>
      <v-card-text class="d-flex flex-column ga-3">
        <TargetPicker :model-value="targets" @update:model-value="setTargets" />
        <v-divider />
        <div>
          <div class="text-subtitle-2 mb-1">{{ tx('common.parameters') }}</div>
          <div class="d-flex flex-wrap ga-2 mb-2">
            <v-btn v-for="p in PRESETS" :key="p.key" size="small" variant="tonal" :title="p.description" :data-test="'cmp-preset-' + p.key" @click="applyBuiltin(p.key)">{{ p.title }}</v-btn>
            <UserPresetMenu :current="{ parameter_ids: pids }" @apply="applyUser" />
          </div>
          <v-autocomplete :model-value="pids" :items="paramItems" :loading="paramsLoading" multiple chips closable-chips :label="tx('analysis.searchParametersIdOrName')"
                          density="compact" variant="outlined" :error-messages="paramsError ?? undefined" :hint="tx('common.upToParameters', { max: maxParams })" persistent-hint
                          data-test="cmp-params" @update:model-value="setParams">
            <template #item="{ props: ip, item }"><v-list-item v-bind="ip" :subtitle="item.sub" /></template>
          </v-autocomplete>
          <div v-if="presetNote" class="text-caption text-medium-emphasis mt-1" data-test="cmp-preset-missing">{{ presetNote }}</div>
        </div>
      </v-card-text>
    </v-card>

    <v-card>
      <v-card-text>
        <div class="d-flex flex-wrap align-center ga-2 mb-2">
          <v-spacer />
          <v-switch :model-value="overlay" color="primary" density="compact" hide-details :label="tx('analysis.overlayByElapsedTime')" data-test="cmp-overlay"
                    @update:model-value="(v: boolean | null) => patch({ overlay: v ? '1' : undefined })" />
        </div>
        <StateBlock :loading="loading" :error="error" :empty="!resp" :empty-text="emptyText">
          <template v-if="resp">
            <v-alert v-for="pid in conflicts" :key="pid" type="warning" variant="tonal" density="compact" class="mb-2 text-body-2" data-test="cmp-unit-conflict">
              <span class="mono">{{ pid }}</span> {{ tx('analysis.unitsDifferBetweenTargetsSo') }}
            </v-alert>
            <div v-for="row in resp.rows" :key="row.parameter_id + '|' + row.unit" class="mb-4" data-test="cmp-row">
              <div class="text-body-2 font-weight-medium mb-1">
                {{ row.name ?? row.parameter_id }} <span class="mono text-medium-emphasis">{{ row.parameter_id }}</span>
                <span v-if="row.unit" class="text-medium-emphasis">［{{ row.unit }}］</span>
                <span v-if="row.missing_reason" class="text-medium-emphasis">— {{ MISSING_LABEL[row.missing_reason] ?? row.missing_reason }}</span>
              </div>
              <v-table v-if="!row.missing_reason" density="compact" class="cmp-table" data-test="cmp-table">
                <thead>
                  <tr>
                    <th>{{ tx('common.target') }}</th>
                    <th v-for="m in METRICS" :key="m.key" class="text-right">{{ m.label }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(c, i) in row.by_target" :key="c.target">
                    <td><span class="dot" :style="{ background: TARGET_COLORS[i % TARGET_COLORS.length] }" />{{ i + 1 }}. {{ resp.targets[i]?.label }}</td>
                    <template v-if="c.stats && c.stats.count">
                      <td v-for="m in METRICS" :key="m.key" class="text-right">
                        {{ fmtNum(c.stats[m.key] as number | null, m.digits) }}
                        <div v-if="m.delta && delta(row, i, m.key)" class="text-caption text-medium-emphasis">{{ delta(row, i, m.key) }}</div>
                      </td>
                    </template>
                    <td v-else :colspan="METRICS.length" class="text-medium-emphasis" data-test="cmp-cell-missing">
                      {{ MISSING_LABEL[c.missing_reason ?? ''] ?? '—' }}<span v-if="c.stats">{{ tx('analysis.count0Missing', { missing: fmtNum(c.stats.missing_count, 0) }) }}</span>
                    </td>
                  </tr>
                </tbody>
              </v-table>
            </div>
            <div class="text-caption text-medium-emphasis">{{ tx('analysis.smallNumbersAreTheDifference') }}</div>
          </template>
        </StateBlock>
      </v-card-text>
    </v-card>

    <v-card v-if="overlay && resp">
      <v-card-text>
        <div class="text-subtitle-2">{{ tx('analysis.overlayByElapsedTime2') }}</div>
        <div class="text-caption text-medium-emphasis mb-2">{{ tx('analysis.eachTargetStartsAt0', { max: OVERLAY_ROWS }) }}</div>
        <StateBlock :loading="overlayLoading" :error="overlayError" :empty="!overlayCharts.length" :empty-text="tx('analysis.noParametersCanBeOverlaid')">
          <div v-for="c in overlayCharts" :key="c.key" class="mb-3" data-test="cmp-overlay-chart">
            <div style="height: 260px"><VChart :option="c.option" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%" /></div>
            <div v-if="c.downsampled" class="text-caption text-warning">{{ tx('analysis.downsampled2') }}</div>
          </div>
        </StateBlock>
      </v-card-text>
    </v-card>
  </div>
</template>

<style scoped>
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
.cmp-table :deep(td), .cmp-table :deep(th) { white-space: nowrap; }
</style>
