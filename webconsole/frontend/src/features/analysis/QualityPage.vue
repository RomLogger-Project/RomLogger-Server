<script setup lang="ts">
// データ品質: sampling period, gaps, coverage, upload delay and missing values per target.
//   ?targets=...
import { computed, ref, watch } from 'vue'
import { store } from '@/shared/store'
import { fmtDateTime, fmtNum } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import TargetPicker from './TargetPicker.vue'
import { analysisApi, MISSING_LABEL, type QualityResponse } from './analysisApi'
import { fmtSeconds, pct, SENSOR_LABEL, streamFlags } from './quality'
import { TARGET_COLORS } from './targets'
import { useAnalysisQuery } from './useAnalysisQuery'

const { targets, setTargets } = useAnalysisQuery()
const resp = ref<QualityResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const showAll = ref(false)
let seq = 0
watch(() => [targets.value.map((t) => t.token).join(','), store.dataClass, store.vehicleId], async () => {
  const my = ++seq, vid = store.vehicleId
  if (!vid || !targets.value.length) { resp.value = null; error.value = null; return }
  loading.value = true; error.value = null
  try {
    const r = await analysisApi.quality(vid, { targets: targets.value.map((t) => t.token), data: store.dataClass, tz: store.displayTz })
    if (my === seq) resp.value = r
  } catch (e) { if (my === seq) { error.value = (e as Error).message; resp.value = null } } finally { if (my === seq) loading.value = false }
}, { immediate: true })
const items = computed(() => (resp.value?.by_target ?? []).map((b, i) => ({ ...b, info: resp.value!.targets[i], color: TARGET_COLORS[i % TARGET_COLORS.length], i })))
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card><v-card-text><TargetPicker :model-value="targets" @update:model-value="setTargets" /></v-card-text></v-card>

    <StateBlock :loading="loading" :error="error" :empty="!resp" empty-text="品質を確認する run または日を追加してください">
      <template v-if="resp">
        <v-card variant="tonal">
          <v-card-text class="text-body-2" data-test="quality-rules">
            <div class="d-flex align-center ga-2 mb-1"><DataClassChip :value="resp.data" /><span class="text-caption">の観測だけを対象にしています。</span></div>
            周期は同じ run・同じセグメント内で連続する観測の間隔です。間隔が中央値の {{ resp.rules.gap_factor }} 倍（最低 {{ resp.rules.gap_min_s }} 秒）を超えたものを「途切れ」と数えます。
            連続率＝途切れ以外の時間 ÷ その系列自身の記録時間、カバレッジ＝途切れ以外の時間 ÷ 対象の時間幅。
            受信遅延＝received_at − captured_at（端末時計のずれを含み、負の値は件数で示します）。これらは記録の状態であり、車両の故障・安全性を判定するものではありません。
          </v-card-text>
        </v-card>

        <v-card v-for="t in items" :key="t.target" class="mt-3" :data-test="'quality-target'">
          <v-card-text>
            <div class="d-flex flex-wrap align-center ga-2 mb-2">
              <span class="dot" :style="{ background: t.color }" />
              <span class="text-subtitle-2">{{ t.i + 1 }}. {{ t.info?.label }}</span>
              <span v-if="t.info?.window" class="text-caption text-medium-emphasis">
                {{ fmtDateTime(t.info.window.from, store.displayTz) }} – {{ fmtDateTime(t.info.window.to, store.displayTz) }}（{{ fmtSeconds(t.window_s) }}）
              </span>
            </div>
            <v-alert v-if="t.missing_reason" type="info" variant="tonal" density="compact">{{ MISSING_LABEL[t.missing_reason] ?? t.missing_reason }}</v-alert>
            <template v-else>
              <v-table density="compact" class="q-table" data-test="quality-streams">
                <thead>
                  <tr><th>系列</th><th class="text-right">観測</th><th class="text-right">周期（中央値）</th><th class="text-right">p95 / 最大</th>
                    <th class="text-right">途切れ</th><th class="text-right">連続率</th><th class="text-right">カバレッジ</th><th class="text-right">受信遅延 中央値 / p95 / 最大</th><th>メモ</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in t.streams" :key="s.sensor_kind" :data-test="'quality-stream-' + s.sensor_kind">
                    <td>{{ SENSOR_LABEL[s.sensor_kind] ?? s.sensor_kind }}</td>
                    <td class="text-right">{{ fmtNum(s.observations, 0) }}</td>
                    <td class="text-right">{{ fmtSeconds(s.period_s.median) }}<span v-if="s.rate_hz" class="text-medium-emphasis">（{{ fmtNum(s.rate_hz, 1) }} Hz）</span></td>
                    <td class="text-right">{{ fmtSeconds(s.period_s.p95) }} / {{ fmtSeconds(s.period_s.max) }}</td>
                    <td class="text-right" data-test="quality-gaps">{{ s.gap_intervals }} 回<span v-if="s.gap_intervals" class="text-medium-emphasis">・{{ fmtSeconds(s.gap_seconds) }}</span></td>
                    <td class="text-right">{{ pct(s.continuity) }}</td>
                    <td class="text-right">{{ pct(s.coverage) }}</td>
                    <td class="text-right">
                      <template v-if="s.delay_s">{{ fmtSeconds(s.delay_s.median) }} / {{ fmtSeconds(s.delay_s.p95) }} / {{ fmtSeconds(s.delay_s.max) }}</template><template v-else>—</template>
                    </td>
                    <td>
                      <v-chip v-for="f in streamFlags(s)" :key="f.text" size="x-small" label :color="f.level === 'warning' ? 'warning' : undefined" variant="tonal" class="mr-1">{{ f.text }}</v-chip>
                    </td>
                  </tr>
                </tbody>
              </v-table>

              <div class="d-flex flex-wrap align-center ga-2 mt-3">
                <span class="text-subtitle-2">gap／event の記録</span>
                <span v-if="!t.markers.length" class="text-body-2 text-medium-emphasis">なし</span>
                <v-chip v-for="m in t.markers" :key="m.kind + m.event_type" size="small" label :color="m.kind === 'gap' ? 'error' : undefined" variant="tonal" data-test="quality-marker">
                  {{ m.kind }}：{{ m.event_type ?? '—' }} × {{ m.count }}<span v-if="m.unknown_class">（区分不明 {{ m.unknown_class }}）</span>
                </v-chip>
                <span v-if="t.markers_truncated" class="text-caption text-warning">件数が多いため一部のみ集計</span>
              </div>

              <div class="d-flex align-center ga-2 mt-3">
                <span class="text-subtitle-2">項目別の欠測</span>
                <v-spacer />
                <v-switch v-model="showAll" density="compact" hide-details label="欠測のない項目も表示" color="primary" />
              </div>
              <v-table density="compact" class="q-table" data-test="quality-params">
                <thead><tr><th>項目</th><th>ID</th><th>単位</th><th>系列</th><th class="text-right">宣言された観測</th><th class="text-right">値あり</th><th class="text-right">欠測</th><th class="text-right">欠測率</th></tr></thead>
                <tbody>
                  <tr v-for="p in t.parameters.filter((p) => showAll || p.missing)" :key="p.parameter_id + '|' + p.unit">
                    <td>{{ p.name ?? '—' }}</td><td class="mono">{{ p.parameter_id }}</td><td>{{ p.unit ?? '—' }}</td><td>{{ SENSOR_LABEL[p.sensor_kind] ?? p.sensor_kind }}</td>
                    <td class="text-right">{{ fmtNum(p.declared, 0) }}</td><td class="text-right">{{ fmtNum(p.present, 0) }}</td>
                    <td class="text-right">{{ fmtNum(p.missing, 0) }}</td><td class="text-right" :class="p.missing ? 'text-warning' : ''">{{ pct(p.missing_ratio) }}</td>
                  </tr>
                  <tr v-if="!showAll && !t.parameters.some((p) => p.missing)"><td colspan="8" class="text-medium-emphasis">欠測のある項目はありません</td></tr>
                </tbody>
              </v-table>
            </template>
          </v-card-text>
        </v-card>
      </template>
    </StateBlock>
  </div>
</template>

<style scoped>
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; }
.q-table :deep(td), .q-table :deep(th) { white-space: nowrap; }
</style>
