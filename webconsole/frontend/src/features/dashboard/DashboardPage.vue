<script setup lang="ts">
// 概況: latest receive times, counts, parameters and recent runs of the selected vehicle.
import { tx } from '@/shared/i18n'
import { deviceName } from '@/shared/deviceName'
import { computed, onMounted, ref } from 'vue'
import { api, type Overview } from '@/shared/api'
import { currentVehicle, store } from '@/shared/store'
import { fmtAge, fmtDateTime, fmtNum } from '@/shared/time'
import { loggerStateLabel } from '@/shared/labels'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import RunsTable from '@/shared/components/RunsTable.vue'
import ParamsTable from '@/shared/components/ParamsTable.vue'

const loading = ref(false)
const error = ref<string | null>(null)
const ov = ref<Overview | null>(null)
const now = ref(Date.now())

async function load() {
  if (!store.vehicleId) return
  loading.value = true; error.value = null
  try { ov.value = await api.overview(store.vehicleId); now.value = Date.now() } catch (e) { error.value = (e as Error).message; ov.value = null } finally { loading.value = false }
}
onMounted(load)

const vehicle = computed(() => currentVehicle())
const KIND: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: 'IMU' }
// Synthetic data (development only) is never shown.
const recent = computed(() => (ov.value?.recent_runs ?? []).filter((r) => r.data_class !== 'synthetic_only'))
const latest = computed(() => (ov.value?.latest ?? []).filter((l) => l.data === 'real'))
const sum = (key: 'real_observations' | 'gap_records' | 'event_records') => recent.value.reduce((n, r) => n + r[key], 0)
const counts = computed(() => ov.value ? [
  { label: tx('common.data'), value: sum('real_observations') },
  { label: tx('common.gapCount'), value: sum('gap_records') },
  { label: tx('common.events'), value: sum('event_records') },
] : [])
</script>

<template>
  <div>
    <div class="d-flex justify-end mb-2">
      <v-btn size="small" :prepend-icon="icons.refresh" :loading="loading" @click="load">{{ tx('dashboard.reload') }}</v-btn>
    </div>

    <StateBlock :loading="loading && !ov" :error="error" :empty="!store.vehicleId" :empty-text="tx('common.noVehicleSelected')">
      <v-row v-if="ov" density="compact">
        <!-- recent runs -->
        <v-col cols="12">
          <v-card data-test="dash-runs">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2">
              <v-icon :icon="icons.calendar" size="small" />{{ tx('dashboard.recentRecordings') }}
              <v-spacer />
              <v-btn size="small" variant="text" to="/calendar">{{ tx('dashboard.calendar') }}</v-btn>
            </v-card-title>
            <RunsTable :items="recent.slice(0, 5)" />
          </v-card>
        </v-col>

        <!-- latest -->
        <v-col cols="12" lg="7">
          <v-card class="h-100" data-test="dash-latest">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.clock" size="small" />{{ tx('common.lastReceived') }}</v-card-title>
            <v-card-text>
              <div v-if="!latest.length" class="text-medium-emphasis">{{ tx('dashboard.noDataReceivedYet') }}</div>
              <v-table v-else density="compact">
                <thead>
                  <tr><th>{{ tx('common.type') }}</th><th>{{ tx('dashboard.received') }}</th><th>{{ tx('dashboard.captured') }}</th></tr>
                </thead>
                <tbody>
                  <tr v-for="l in latest" :key="l.sensor_kind + l.data">
                    <td class="font-weight-medium">{{ KIND[l.sensor_kind] ?? l.sensor_kind }}</td>
                    <td class="text-no-wrap py-1"><div class="font-weight-medium">{{ fmtAge(l.last_received_at, now) }}</div>
                      <div class="text-caption text-medium-emphasis">{{ fmtDateTime(l.last_received_at, store.displayTz) }}</div></td>
                    <td class="text-no-wrap py-1"><div class="font-weight-medium">{{ fmtAge(l.last_captured_at, now) }}</div>
                      <div class="text-caption text-medium-emphasis">{{ fmtDateTime(l.last_captured_at, store.displayTz) }}</div></td>
                  </tr>
                </tbody>
              </v-table>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- vehicle / devices -->
        <v-col cols="12" lg="5">
          <v-card class="h-100" data-test="dash-vehicle">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.vehicle" size="small" />{{ tx('common.vehiclesDevices') }}</v-card-title>
            <v-card-text>
              <div class="text-body-1 font-weight-medium">{{ vehicle?.display_name ?? '—' }}</div>
              <div class="text-caption text-medium-emphasis mono mb-2">{{ ov.vehicle_id }}</div>
              <v-divider class="my-2" />
              <div v-if="!vehicle?.devices.length" class="text-medium-emphasis">{{ tx('dashboard.noDevicesRegistered') }}</div>
              <div v-for="d in vehicle?.devices ?? []" :key="d.device_id" class="py-1">
                <div class="d-flex align-center flex-wrap ga-2">
                  <span :title="d.device_id">{{ d.display_name ?? tx('dashboard.device', { id: deviceName(d.device_id) }) }}</span>
                  <v-chip v-if="d.revoked" size="x-small" color="error" variant="tonal" label>{{ tx('common.disabled') }}</v-chip>
                  <span v-if="d.agent_version" class="text-caption text-medium-emphasis">{{ tx('dashboard.app', { version: d.agent_version }) }}</span>
                </div>
                <div v-if="d.revoked" class="text-caption text-medium-emphasis">{{ tx('dashboard.disabledAt', { time: fmtDateTime(d.revoked_at, store.displayTz) }) }}</div>
                <div v-if="d.logger_state" class="text-caption">
                  {{ tx('dashboard.status', { state: loggerStateLabel(d.logger_state), time: fmtDateTime(d.status_reported_at, store.displayTz), ago: fmtAge(d.status_reported_at, now) }) }}
                </div>
                <div v-else-if="!d.revoked" class="text-caption text-medium-emphasis">{{ tx('dashboard.noStatusReceived') }}</div>
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- counts -->
        <v-col cols="12">
          <v-card data-test="dash-counts">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.data" size="small" />{{ tx('common.count') }}<span class="text-caption text-medium-emphasis">{{ tx('dashboard.totalOfTheLatestRecordings', { count: recent.length }) }}</span></v-card-title>
            <v-card-text>
              <div class="count-grid">
                <div v-for="(c, i) in counts" :key="i" class="count-tile">
                  <div class="text-caption text-medium-emphasis">{{ c.label }}</div>
                  <div class="text-h6">{{ fmtNum(c.value, 0) }}</div>
                </div>
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- parameters -->
        <v-col cols="12">
          <v-card data-test="dash-params">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.analysis" size="small" />{{ tx('common.parameters2', { count: ov.parameters.length }) }}</v-card-title>
            <ParamsTable :items="ov.parameters" />
          </v-card>
        </v-col>
      </v-row>
    </StateBlock>
  </div>
</template>

<style scoped>
.count-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
.count-tile { border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 6px; padding: 8px 12px; }
</style>
