<script setup lang="ts">
// 概況: latest receive times, counts, parameters and recent runs of the selected vehicle.
import { computed, onMounted, ref } from 'vue'
import { api, type Overview } from '@/shared/api'
import { currentVehicle, store } from '@/shared/store'
import { fmtAge, fmtDateTime, fmtNum } from '@/shared/time'
import { loggerStateLabel } from '@/shared/labels'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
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
const short = (id: string) => id.slice(0, 8)
// Runs that hold only test data are left out in normal use.
const recent = computed(() => (ov.value?.recent_runs ?? []).filter((r) => store.testData || r.data_class !== 'synthetic_only'))
const latest = computed(() => (ov.value?.latest ?? []).filter((l) => store.testData || l.data === 'real'))
const sum = (key: 'real_observations' | 'synthetic_observations' | 'gap_records' | 'event_records') => recent.value.reduce((n, r) => n + r[key], 0)
const counts = computed(() => ov.value ? [
  { label: 'データ', value: sum('real_observations'), cls: 'real' },
  ...(store.testData ? [{ label: 'データ', value: sum('synthetic_observations'), cls: 'synthetic' }] : []),
  { label: '欠測', value: sum('gap_records') },
  { label: 'イベント', value: sum('event_records') },
] : [])
</script>

<template>
  <div>
    <div class="d-flex justify-end mb-2">
      <v-btn size="small" :prepend-icon="icons.refresh" :loading="loading" @click="load">再読込</v-btn>
    </div>

    <StateBlock :loading="loading && !ov" :error="error" :empty="!store.vehicleId" empty-text="車両が選択されていません">
      <v-row v-if="ov" density="compact">
        <!-- recent runs -->
        <v-col cols="12">
          <v-card data-test="dash-runs">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2">
              <v-icon :icon="icons.calendar" size="small" />最近の記録
              <v-spacer />
              <v-btn size="small" variant="text" to="/calendar">カレンダーへ</v-btn>
            </v-card-title>
            <RunsTable :items="recent.slice(0, 5)" />
          </v-card>
        </v-col>

        <!-- latest -->
        <v-col cols="12" lg="7">
          <v-card class="h-100" data-test="dash-latest">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.clock" size="small" />最終受信</v-card-title>
            <v-card-text>
              <div v-if="!latest.length" class="text-medium-emphasis">受信したデータはありません</div>
              <v-table v-else density="compact">
                <thead>
                  <tr><th>種別</th><th v-if="store.testData">区分</th><th>受信</th><th>取得</th></tr>
                </thead>
                <tbody>
                  <tr v-for="l in latest" :key="l.sensor_kind + l.data">
                    <td class="font-weight-medium">{{ KIND[l.sensor_kind] ?? l.sensor_kind }}</td>
                    <td v-if="store.testData"><DataClassChip :value="l.data" size="x-small" /></td>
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
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.vehicle" size="small" />車両・端末</v-card-title>
            <v-card-text>
              <div class="text-body-1 font-weight-medium">{{ vehicle?.display_name ?? '—' }}</div>
              <div class="text-caption text-medium-emphasis mono mb-2">{{ ov.vehicle_id }}</div>
              <v-divider class="my-2" />
              <div v-if="!vehicle?.devices.length" class="text-medium-emphasis">登録された端末はありません</div>
              <div v-for="d in vehicle?.devices ?? []" :key="d.device_id" class="py-1">
                <div class="d-flex align-center flex-wrap ga-2">
                  <span class="mono" :title="d.device_id">端末 {{ short(d.device_id) }}</span>
                  <v-chip v-if="d.revoked" size="x-small" color="error" variant="tonal" label>無効</v-chip>
                  <span v-if="d.agent_version" class="text-caption text-medium-emphasis">アプリ {{ d.agent_version }}</span>
                </div>
                <div v-if="d.revoked" class="text-caption text-medium-emphasis">無効にした日時：{{ fmtDateTime(d.revoked_at, store.displayTz) }}</div>
                <div v-if="d.logger_state" class="text-caption">
                  状態：{{ loggerStateLabel(d.logger_state) }}（{{ fmtDateTime(d.status_reported_at, store.displayTz) }}・{{ fmtAge(d.status_reported_at, now) }}）
                </div>
                <div v-else-if="!d.revoked" class="text-caption text-medium-emphasis">状態の受信なし</div>
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- counts -->
        <v-col cols="12">
          <v-card data-test="dash-counts">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.real" size="small" />件数<span class="text-caption text-medium-emphasis">直近 {{ recent.length }} 件の記録の合計</span></v-card-title>
            <v-card-text>
              <div class="count-grid">
                <div v-for="(c, i) in counts" :key="i" class="count-tile">
                  <div class="text-caption text-medium-emphasis d-flex align-center ga-1">
                    {{ c.label }} <DataClassChip v-if="c.cls" :value="c.cls" size="x-small" />
                  </div>
                  <div class="text-h6">{{ fmtNum(c.value, 0) }}</div>
                </div>
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- parameters -->
        <v-col cols="12">
          <v-card data-test="dash-params">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.analysis" size="small" />計測項目（{{ ov.parameters.length }}）</v-card-title>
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
