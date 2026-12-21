<script setup lang="ts">
// 分布・散布図: histogram of one parameter and scatter of two parameters, per target.
//   ?targets=... &h=P8 &bins=40 &hmode=count|ratio &x=P8 &y=P25 &tol=250
import { computed, ref, watch } from 'vue'
import { useTheme } from 'vuetify'
import { store } from '@/shared/store'
import { fmtNum } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import TargetPicker from './TargetPicker.vue'
import UserPresetMenu from './UserPresetMenu.vue'
import { VChart } from './charts'
import { analysisApi, MISSING_LABEL, type HistogramResponse, type PairsResponse } from './analysisApi'
import { buildHistogram, buildScatter, type HistMode } from './distributionCharts'
import { TARGET_COLORS } from './targets'
import { one, useAnalysisQuery, useParameters } from './useAnalysisQuery'
import type { UserPreset } from './userPresets'

const theme = useTheme()
const { route, targets, patch, setTargets } = useAnalysisQuery()
const { items: paramItems, loading: paramsLoading, error: paramsError, ids: available } = useParameters()

const h = computed(() => one(route.query.h))
const bins = computed(() => Math.min(200, Math.max(5, Number(route.query.bins) || 40)))
const hmode = computed<HistMode>(() => (route.query.hmode === 'ratio' ? 'ratio' : 'count'))
const x = computed(() => one(route.query.x))
const y = computed(() => one(route.query.y))
const tol = computed(() => { const v = Number(route.query.tol); return Number.isFinite(v) && route.query.tol !== undefined ? Math.min(5000, Math.max(0, Math.round(v))) : 250 })
const tolInput = ref(String(tol.value))
watch(tol, (v) => { tolInput.value = String(v) })
function applyTol() { const v = Number(tolInput.value); if (Number.isFinite(v)) patch({ tol: String(Math.min(5000, Math.max(0, Math.round(v)))) }) }
const tokens = computed(() => targets.value.map((t) => t.token))
const presetNote = ref<string | null>(null)
function applyUser(p: UserPreset) {
  const miss = [p.x, p.y, ...p.parameter_ids].filter((id): id is string => !!id && !available.value.has(id))
  presetNote.value = miss.length ? `未取得：${[...new Set(miss)].join('、')}` : null
  patch({ x: p.x && available.value.has(p.x) ? p.x : undefined, y: p.y && available.value.has(p.y) ? p.y : undefined,
          h: p.parameter_ids.find((id) => available.value.has(id)), tol: p.tolerance_ms !== undefined ? String(p.tolerance_ms) : undefined })
}

// ---- histogram ---------------------------------------------------------------------
const hist = ref<HistogramResponse | null>(null)
const histLoading = ref(false)
const histError = ref<string | null>(null)
let hs = 0
watch(() => [tokens.value.join(','), h.value, bins.value, store.dataClass, store.vehicleId], async () => {
  const my = ++hs, vid = store.vehicleId
  if (!vid || !tokens.value.length || !h.value) { hist.value = null; histError.value = null; return }
  histLoading.value = true; histError.value = null
  try {
    const r = await analysisApi.histogram(vid, { targets: tokens.value, parameter_id: h.value, bins: bins.value, data: store.dataClass, tz: store.displayTz })
    if (my === hs) hist.value = r
  } catch (e) { if (my === hs) { histError.value = (e as Error).message; hist.value = null } } finally { if (my === hs) histLoading.value = false }
}, { immediate: true })
const histCharts = computed(() => (hist.value?.groups ?? []).filter((g) => g.edges.length).map((g) => ({
  key: String(g.unit), group: g, option: buildHistogram(g, hist.value!.targets, hmode.value, theme.current.value.dark),
})))

// ---- scatter -------------------------------------------------------------------------
const pairs = ref<PairsResponse | null>(null)
const pairsLoading = ref(false)
const pairsError = ref<string | null>(null)
let ps = 0
watch(() => [tokens.value.join(','), x.value, y.value, tol.value, store.dataClass, store.vehicleId], async () => {
  const my = ++ps, vid = store.vehicleId
  if (!vid || !tokens.value.length || !x.value || !y.value || x.value === y.value) { pairs.value = null; pairsError.value = null; return }
  pairsLoading.value = true; pairsError.value = null
  try {
    const r = await analysisApi.pairs(vid, { targets: tokens.value, x: x.value, y: y.value, tolerance_ms: tol.value, data: store.dataClass, tz: store.displayTz })
    if (my === ps) pairs.value = r
  } catch (e) { if (my === ps) { pairsError.value = (e as Error).message; pairs.value = null } } finally { if (my === ps) pairsLoading.value = false }
}, { immediate: true })
const scatterOption = computed(() => (pairs.value && pairs.value.by_target.some((c) => c.points.length)
  ? buildScatter(pairs.value.x, pairs.value.y, pairs.value.by_target, pairs.value.targets, theme.current.value.dark) : null))
const targetLabel = (key: string, list: { key: string; label: string }[]) => {
  const i = list.findIndex((t) => t.key === key)
  return { i, label: `${i + 1}. ${list[i]?.label ?? key}`, color: TARGET_COLORS[i % TARGET_COLORS.length] }
}
const needTargets = '比較する run または日を追加してください'
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card>
      <v-card-text class="d-flex flex-column ga-3">
        <TargetPicker :model-value="targets" @update:model-value="setTargets" />
        <div class="d-flex flex-wrap align-center ga-2">
          <UserPresetMenu :current="{ parameter_ids: h ? [h] : [], x, y, tolerance_ms: tol }" @apply="applyUser" />
          <span v-if="presetNote" class="text-caption text-medium-emphasis" data-test="dist-preset-missing">{{ presetNote }}（補完しません）</span>
        </div>
      </v-card-text>
    </v-card>

    <v-card>
      <v-card-text>
        <div class="d-flex flex-wrap align-center ga-2 mb-2">
          <span class="text-subtitle-2">ヒストグラム</span>
          <DataClassChip :value="store.dataClass" />
          <v-spacer />
          <v-btn-toggle :model-value="hmode" mandatory density="compact" variant="outlined" data-test="hist-mode"
                        @update:model-value="(v: string) => patch({ hmode: v === 'ratio' ? 'ratio' : undefined })">
            <v-btn value="count" size="small">件数</v-btn>
            <v-btn value="ratio" size="small">割合（対象ごと）</v-btn>
          </v-btn-toggle>
        </div>
        <v-row density="compact">
          <v-col cols="12" md="8">
            <v-autocomplete :model-value="h ?? null" :items="paramItems" :loading="paramsLoading" :error-messages="paramsError ?? undefined"
                            label="項目" density="compact" variant="outlined" hide-details="auto" data-test="hist-param"
                            @update:model-value="(v: string | null) => patch({ h: v ?? undefined })">
              <template #item="{ props: ip, item }"><v-list-item v-bind="ip" :subtitle="item.sub" /></template>
            </v-autocomplete>
          </v-col>
          <v-col cols="12" md="4">
            <v-select :model-value="bins" :items="[10, 20, 40, 80, 160]" label="区間数" density="compact" variant="outlined" hide-details
                      data-test="hist-bins" @update:model-value="(v: number) => patch({ bins: String(v) })" />
          </v-col>
        </v-row>
        <div class="text-caption text-medium-emphasis my-2">区間は全対象で共通（同じ単位どうし）。原本の値だけを数え、欠測は含めません。「割合」は対象ごとの合計を 100% とした比較です。</div>
        <StateBlock :loading="histLoading" :error="histError" :empty="!hist" :empty-text="!tokens.length ? needTargets : '項目を選択してください'">
          <template v-if="hist">
            <v-alert v-if="hist.missing_reason" type="info" variant="tonal" density="compact">{{ MISSING_LABEL[hist.missing_reason] }}</v-alert>
            <v-alert v-if="hist.notes.length" type="warning" variant="tonal" density="compact" class="mb-2" data-test="hist-unit-conflict">
              対象によって単位が異なるため、単位ごとに別のヒストグラムで示します（換算しません）。
            </v-alert>
            <div v-for="c in histCharts" :key="c.key" class="mb-3" data-test="hist-chart">
              <div style="height: 300px"><VChart :option="c.option" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%" /></div>
              <div class="d-flex flex-wrap ga-2 text-caption">
                <span v-for="t in c.group.by_target" :key="t.target">
                  <span class="dot" :style="{ background: targetLabel(t.target, hist.targets).color }" />{{ targetLabel(t.target, hist.targets).label }}：
                  <template v-if="t.stats && t.stats.count">{{ fmtNum(t.stats.count, 0) }} 件・欠測 {{ fmtNum(t.stats.missing_count, 0) }}</template>
                  <template v-else>{{ MISSING_LABEL[t.missing_reason ?? ''] ?? '—' }}</template>
                </span>
              </div>
            </div>
            <div v-for="g in hist.groups.filter((g) => !g.edges.length)" :key="'e' + g.unit" class="text-body-2 text-medium-emphasis">
              {{ g.unit ?? '単位なし' }}：この対象には値がありません
            </div>
          </template>
        </StateBlock>
      </v-card-text>
    </v-card>

    <v-card>
      <v-card-text>
        <div class="d-flex flex-wrap align-center ga-2 mb-2">
          <span class="text-subtitle-2">散布図（2 項目の組）</span>
          <DataClassChip :value="store.dataClass" />
        </div>
        <v-row density="compact">
          <v-col cols="12" md="5">
            <v-autocomplete :model-value="x ?? null" :items="paramItems" label="横軸 (x)" density="compact" variant="outlined" hide-details data-test="pair-x"
                            @update:model-value="(v: string | null) => patch({ x: v ?? undefined })" />
          </v-col>
          <v-col cols="12" md="5">
            <v-autocomplete :model-value="y ?? null" :items="paramItems" label="縦軸 (y)" density="compact" variant="outlined" hide-details data-test="pair-y"
                            @update:model-value="(v: string | null) => patch({ y: v ?? undefined })" />
          </v-col>
          <v-col cols="12" md="2">
            <v-text-field v-model="tolInput" type="number" min="0" max="5000" step="50" label="許容差 (ms)" density="compact" variant="outlined" hide-details
                          data-test="pair-tol" @change="applyTol" @keyup.enter="applyTol" />
          </v-col>
        </v-row>
        <v-alert type="info" variant="tonal" density="compact" class="my-2 text-body-2" data-test="pair-rule">
          時刻合わせ：x の各サンプルに、同じ run の y のうち取得時刻（captured_at）が最も近いサンプルを、差が許容差 {{ tol }} ms 以内のときだけ組にします。
          補間・直前値の保持はしません。許容差を超えるものは「未ペア」として数え、点にしません。同じ記録の ECU 項目どうしは時刻差 0 です。
        </v-alert>
        <div v-if="x && y && x === y" class="text-body-2 text-error">x と y には別の項目を選んでください</div>
        <StateBlock :loading="pairsLoading" :error="pairsError" :empty="!pairs" :empty-text="!tokens.length ? needTargets : 'x と y を選択してください'">
          <template v-if="pairs">
            <div v-if="scatterOption" style="height: 420px" data-test="pair-chart">
              <VChart :option="scatterOption" :update-options="{ notMerge: true }" autoresize style="height: 100%; width: 100%" />
            </div>
            <v-alert v-else type="info" variant="tonal" density="compact" class="my-2" data-test="pair-empty">許容差内で組になった値がありません（値は作りません）</v-alert>
            <v-table density="compact" class="mt-2 pair-table" data-test="pair-stats">
              <thead>
                <tr><th>対象</th><th class="text-right">x 件数</th><th class="text-right">y 件数</th><th class="text-right">ペア</th><th class="text-right">未ペア (x)</th>
                  <th class="text-right">y の重複利用</th><th class="text-right">時刻差 中央値/最大</th><th>表示</th></tr>
              </thead>
              <tbody>
                <tr v-for="c in pairs.by_target" :key="c.target">
                  <td><span class="dot" :style="{ background: targetLabel(c.target, pairs.targets).color }" />{{ targetLabel(c.target, pairs.targets).label }}</td>
                  <template v-if="c.missing_reason && !c.paired">
                    <td colspan="7" class="text-medium-emphasis">{{ MISSING_LABEL[c.missing_reason] ?? c.missing_reason }}
                      <span v-if="c.x_count || c.y_count">（x {{ fmtNum(c.x_count, 0) }} 件・y {{ fmtNum(c.y_count, 0) }} 件）</span></td>
                  </template>
                  <template v-else>
                    <td class="text-right">{{ fmtNum(c.x_count, 0) }}</td><td class="text-right">{{ fmtNum(c.y_count, 0) }}</td>
                    <td class="text-right">{{ fmtNum(c.paired, 0) }}</td><td class="text-right">{{ fmtNum(c.unpaired_x, 0) }}</td>
                    <td class="text-right">{{ fmtNum(c.y_reused, 0) }}</td>
                    <td class="text-right">{{ c.dt_abs_ms ? `${fmtNum(c.dt_abs_ms.median, 0)} / ${fmtNum(c.dt_abs_ms.max, 0)} ms` : '—' }}</td>
                    <td class="text-no-wrap">{{ c.sampled ? `間引き（${c.stride} 点に 1 点・${fmtNum(c.points.length, 0)} 点）` : `全 ${fmtNum(c.points.length, 0)} 点` }}</td>
                  </template>
                </tr>
              </tbody>
            </v-table>
            <div class="text-caption text-medium-emphasis mt-1">y の重複利用：y が x より低頻度のとき、同じ y のサンプルが複数の x と組になった数。相関は関係の目安で、原因や故障の判定ではありません。</div>
          </template>
        </StateBlock>
      </v-card-text>
    </v-card>
  </div>
</template>

<style scoped>
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
.pair-table :deep(td), .pair-table :deep(th) { white-space: nowrap; }
</style>
