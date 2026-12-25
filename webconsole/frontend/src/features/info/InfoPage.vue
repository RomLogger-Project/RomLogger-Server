<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed } from 'vue'
import LanguageSelect from '@/shared/components/LanguageSelect.vue'
import { store } from '@/shared/store'
import { fmtNum } from '@/shared/time'
import { icons } from '@/shared/icons'

const st = computed(() => store.status)
const LIMIT_LABEL: Record<string, string> = {
  series_max_params: tx('info.analysisParametersShownAtOnce'),
  series_max_span_hours: tx('info.analysisLengthShownAtOnce'),
  series_max_points: tx('info.analysisPointsPerChartLine'),
  series_break_seconds: tx('info.analysisIntervalThatBreaksA'),
  runs_max_days: tx('info.recordingSearchPeriodDays'),
  export_max_rows: tx('info.csvRows'),
  export_max_span_days: tx('info.csvPeriodDays'),
  gnss_break_seconds: tx('info.tripsIntervalThatBreaksA'),
  gnss_max_accuracy_m: tx('info.tripsMaximumPositionErrorUsed'),
  gnss_max_speed_mps: tx('info.tripsSpeedTreatedAsAn'),
}
const limits = computed(() => Object.entries(st.value?.limits ?? {}).filter(([k, v]) => typeof v === 'number' && k in LIMIT_LABEL))
const ADMIN_LABEL: Record<string, string> = { disabled: tx('common.disabled'), ok: tx('info.available'), unavailable: tx('info.cannotConnect') }
</script>

<template>
  <v-row density="compact">
    <!-- settings -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-settings">
        <v-card-title class="text-subtitle-1">{{ tx('info.displaySettings') }}</v-card-title>
        <v-card-text>
          <div class="text-subtitle-2 mb-1">{{ tx('info.theme') }}</div>
          <v-btn-toggle v-model="store.theme" mandatory density="compact" variant="outlined" data-test="info-theme">
            <v-btn value="light" size="small">{{ tx('common.light') }}</v-btn>
            <v-btn value="dark" size="small">{{ tx('common.dark') }}</v-btn>
            <v-btn value="system" size="small">{{ tx('common.system') }}</v-btn>
          </v-btn-toggle>

          <div class="text-subtitle-2 mt-4 mb-1">{{ tx('info.language') }}</div>
          <LanguageSelect />

          <v-divider class="my-4" />
          <div class="text-subtitle-2 d-flex align-center ga-2"><v-icon :icon="icons.map" size="small" />{{ tx('common.backgroundMap') }}</div>
          <v-switch v-model="store.tilesConsent" color="primary" density="compact" hide-details data-test="info-tiles-consent" :label="tx('info.showABackgroundMapIn')" />
          <div class="text-body-2">
            {{ tx('info.mapImagesAreLoadedFrom') }}<span class="mono">{{ st?.map_tiles.provider_origin ?? '—' }}</span>{{ tx('info.itReceivesTheAreaYou') }}
          </div>

        </v-card-text>
      </v-card>
    </v-col>

    <!-- server status -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-status">
        <v-card-title class="text-subtitle-1">{{ tx('info.serverStatus') }}</v-card-title>
        <v-card-text>
          <v-alert v-if="!st" type="error" variant="tonal" density="compact">{{ tx('info.cannotGetTheServerStatus', { message: store.statusError ? tx('info.separator') + store.statusError : '' }) }}</v-alert>
          <template v-else>
            <dl class="kv">
              <dt>{{ tx('info.version') }}</dt><dd class="mono" data-test="info-version">{{ st.version }}</dd>
              <dt>{{ tx('info.database') }}</dt>
              <dd>
                <v-chip size="small" label variant="tonal" :color="st.contract.ok ? 'success' : 'error'" :prepend-icon="st.contract.ok ? icons.ok : icons.error" data-test="info-contract">
                  {{ st.contract.ok ? tx('info.ok') : tx('info.notMatchingDataHidden') }}
                </v-chip>
                <span class="mono text-caption ml-2">{{ st.contract.schema_version ?? tx('info.unknownVersion') }}</span>
              </dd>
              <dt>{{ tx('info.changingMeasurementDisplay') }}</dt><dd data-test="info-admin-state">{{ ADMIN_LABEL[st.admin ?? 'disabled'] }}</dd>
              <dt>{{ tx('info.timeZone') }}</dt><dd class="mono">{{ store.displayTz }}</dd>
            </dl>
            <v-alert v-if="!st.contract.ok" type="error" variant="tonal" density="compact" class="mt-3" data-test="info-contract-problems">
              <div class="mono text-caption mb-1">{{ st.contract.code }}</div>
              <ul class="pl-4"><li v-for="p in st.contract.problems" :key="p">{{ p }}</li></ul>
            </v-alert>
          </template>
        </v-card-text>
      </v-card>
    </v-col>

    <!-- help -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-help">
        <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.help" size="small" />{{ tx('info.howToReadTheData') }}</v-card-title>
        <v-card-text>
          <ul class="pl-4 text-body-2 help-list">
            <li>{{ tx('info.whereAChartLineBreaks') }}</li>
            <li>{{ tx('info.chartsWithManyPointsAre') }}</li>
            <li>{{ tx('info.imuAccelerationAndAngularVelocity') }}</li>
            <li>{{ tx('info.capturedIsWhenTheDevice') }}</li>
          </ul>
        </v-card-text>
      </v-card>
    </v-col>

    <!-- limits -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-limits">
        <v-card-title class="text-subtitle-1">{{ tx('info.limits') }}</v-card-title>
        <v-table density="compact">
          <tbody>
            <tr v-for="[k, v] in limits" :key="k"><td>{{ LIMIT_LABEL[k] }}</td><td class="text-end">{{ fmtNum(v, 3) }}</td></tr>
            <tr v-if="!limits.length"><td colspan="2" class="text-medium-emphasis">{{ tx('info.notAvailable') }}</td></tr>
          </tbody>
        </v-table>
      </v-card>
    </v-col>
  </v-row>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 8px 16px; margin: 0; align-items: center; }
.kv dt { opacity: 0.75; font-size: 0.875rem; }
.kv dd { margin: 0; min-width: 0; word-break: break-all; }
.help-list li { margin-bottom: 6px; }
@media (max-width: 600px) { .kv { grid-template-columns: 1fr; gap: 2px 0; } .kv dd { margin-bottom: 8px; } }
</style>
