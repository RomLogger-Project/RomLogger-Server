<script setup lang="ts">
// データ品質: sampling period, gaps, coverage, upload delay and missing values per target.
//   ?targets=...
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { store } from '@/shared/store'
import { eventLabel } from '@/shared/labels'
import { fmtDateTime, fmtNum } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import TargetPicker from './TargetPicker.vue'
import { REAL } from '@/shared/api'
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
watch(() => [targets.value.map((t) => t.token).join(','), store.vehicleId], async () => {
  const my = ++seq, vid = store.vehicleId
  if (!vid || !targets.value.length) { resp.value = null; error.value = null; return }
  loading.value = true; error.value = null
  try {
    const r = await analysisApi.quality(vid, { targets: targets.value.map((t) => t.token), data: REAL, tz: store.displayTz })
    if (my === seq) resp.value = r
  } catch (e) { if (my === seq) { error.value = (e as Error).message; resp.value = null } } finally { if (my === seq) loading.value = false }
}, { immediate: true })
const items = computed(() => (resp.value?.by_target ?? []).map((b, i) => ({ ...b, info: resp.value!.targets[i], color: TARGET_COLORS[i % TARGET_COLORS.length], i })))
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card><v-card-text><TargetPicker :model-value="targets" @update:model-value="setTargets" /></v-card-text></v-card>

    <StateBlock :loading="loading" :error="error" :empty="!resp" :empty-text="tx('analysis.addRecordingsOrDaysTo2')">
      <template v-if="resp">
        <v-card>
          <v-card-text class="text-body-2" data-test="quality-rules">
            <ul class="pl-4">
              <li>{{ tx('analysis.breaksHowOftenTheInterval', { factor: resp.rules.gap_factor, seconds: resp.rules.gap_min_s }) }}</li>
              <li>{{ tx('analysis.continuityShareOfTheSeries') }}</li>
              <li>{{ tx('analysis.coverageShareOfTheWhole') }}</li>
              <li>{{ tx('analysis.receiveDelayTimeFromCapture') }}</li>
            </ul>
          </v-card-text>
        </v-card>

        <v-card v-for="t in items" :key="t.target" class="mt-3" :data-test="'quality-target'">
          <v-card-text>
            <div class="d-flex flex-wrap align-center ga-2 mb-2">
              <span class="dot" :style="{ background: t.color }" />
              <span class="text-subtitle-2">{{ t.i + 1 }}. {{ t.info?.label }}</span>
              <span v-if="t.info?.window" class="text-caption text-medium-emphasis">
                {{ tx('analysis.joinFromToDuration', { from: fmtDateTime(t.info.window.from, store.displayTz), to: fmtDateTime(t.info.window.to, store.displayTz), duration: fmtSeconds(t.window_s) }) }}
              </span>
            </div>
            <v-alert v-if="t.missing_reason" type="info" variant="tonal" density="compact">{{ MISSING_LABEL[t.missing_reason] ?? t.missing_reason }}</v-alert>
            <template v-else>
              <v-table density="compact" class="q-table" data-test="quality-streams">
                <thead>
                  <tr><th>{{ tx('analysis.series') }}</th><th class="text-right">{{ tx('common.dataCount') }}</th><th class="text-right">{{ tx('analysis.intervalMedian') }}</th><th class="text-right">{{ tx('analysis.n95thPctMax') }}</th>
                    <th class="text-right">{{ tx('analysis.breaks') }}</th><th class="text-right">{{ tx('analysis.continuity') }}</th><th class="text-right">{{ tx('analysis.coverage') }}</th><th class="text-right">{{ tx('analysis.receiveDelayMedian95thPct') }}</th><th>{{ tx('analysis.notes') }}</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in t.streams" :key="s.sensor_kind" :data-test="'quality-stream-' + s.sensor_kind">
                    <td>{{ SENSOR_LABEL[s.sensor_kind] ?? s.sensor_kind }}</td>
                    <td class="text-right">{{ fmtNum(s.observations, 0) }}</td>
                    <td class="text-right">{{ fmtSeconds(s.period_s.median) }}<span v-if="s.rate_hz" class="text-medium-emphasis">{{ tx('analysis.hz', { hz: fmtNum(s.rate_hz, 1) }) }}</span></td>
                    <td class="text-right">{{ fmtSeconds(s.period_s.p95) }} / {{ fmtSeconds(s.period_s.max) }}</td>
                    <td class="text-right" data-test="quality-gaps">{{ tx('analysis.joinCount', { count: s.gap_intervals }) }}<span v-if="s.gap_intervals" class="text-medium-emphasis">{{ tx('analysis.joinDuration', { duration: fmtSeconds(s.gap_seconds) }) }}</span></td>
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
                <span class="text-subtitle-2">{{ tx('analysis.gapsEvents') }}</span>
                <span v-if="!t.markers.length" class="text-body-2 text-medium-emphasis">{{ tx('common.no') }}</span>
                <v-chip v-for="m in t.markers" :key="m.kind + m.event_type" size="small" label :color="m.kind === 'gap' ? 'error' : undefined" variant="tonal" data-test="quality-marker">
                  {{ tx('analysis.joinKindNameCount', { kind: m.kind === 'gap' ? tx('common.gapKind') : tx('common.eventKind'), name: eventLabel(m.event_type), count: m.count }) }}
                </v-chip>
                <span v-if="t.markers_truncated" class="text-caption text-warning">{{ tx('analysis.onlyPartIsCountedBecause') }}</span>
              </div>

              <div class="d-flex align-center ga-2 mt-3">
                <span class="text-subtitle-2">{{ tx('analysis.missingValuesByParameter') }}</span>
                <v-spacer />
                <v-switch v-model="showAll" density="compact" hide-details :label="tx('analysis.showParametersWithNoMissing')" color="primary" />
              </div>
              <v-table density="compact" class="q-table" data-test="quality-params">
                <thead><tr><th>{{ tx('common.parameters') }}</th><th>ID</th><th>{{ tx('common.unit') }}</th><th>{{ tx('analysis.series') }}</th><th class="text-right">{{ tx('analysis.readings') }}</th><th class="text-right">{{ tx('analysis.withValue') }}</th><th class="text-right">{{ tx('common.missing') }}</th><th class="text-right">{{ tx('analysis.missingRate') }}</th></tr></thead>
                <tbody>
                  <tr v-for="p in t.parameters.filter((p) => showAll || p.missing)" :key="p.parameter_id + '|' + p.unit">
                    <td>{{ p.name ?? '—' }}</td><td class="mono">{{ p.parameter_id }}</td><td>{{ p.unit ?? '—' }}</td><td>{{ SENSOR_LABEL[p.sensor_kind] ?? p.sensor_kind }}</td>
                    <td class="text-right">{{ fmtNum(p.declared, 0) }}</td><td class="text-right">{{ fmtNum(p.present, 0) }}</td>
                    <td class="text-right">{{ fmtNum(p.missing, 0) }}</td><td class="text-right" :class="p.missing ? 'text-warning' : ''">{{ pct(p.missing_ratio) }}</td>
                  </tr>
                  <tr v-if="!showAll && !t.parameters.some((p) => p.missing)"><td colspan="8" class="text-medium-emphasis">{{ tx('analysis.noParametersHaveMissingValues') }}</td></tr>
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
