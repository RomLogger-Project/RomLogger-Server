<script setup lang="ts">
// 概況: latest receive times, counts, parameters and recent runs of the selected vehicle.
import { computed, onMounted, ref } from 'vue'
import { api, type Overview } from '@/shared/api'
import { currentVehicle, store } from '@/shared/store'
import { fmtAge, fmtDateTime, fmtNum } from '@/shared/time'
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
const isEmpty = computed(() => !!ov.value && ov.value.runs === 0)
const scope = computed(() => `直近${ov.value?.counts_scope_runs ?? 0} run`)
const counts = computed(() => ov.value ? [
  { label: 'run 数（全期間）', value: ov.value.runs },
  { label: `観測レコード（${scope.value}）`, value: ov.value.real_observations, cls: 'real' },
  { label: `観測レコード（${scope.value}）`, value: ov.value.synthetic_observations, cls: 'synthetic' },
  { label: `欠測(gap)記録（${scope.value}）`, value: ov.value.gap_records },
  { label: `イベント記録（${scope.value}）`, value: ov.value.event_records },
] : [])
</script>

<template>
  <div>
    <div class="d-flex align-center mb-2">
      <div class="text-h6">概況</div>
      <v-spacer />
      <v-btn size="small" :prepend-icon="icons.refresh" :loading="loading" @click="load">再読込</v-btn>
    </div>

    <StateBlock :loading="loading && !ov" :error="error" :empty="!store.vehicleId" empty-text="車両が選択されていません">
      <v-row v-if="ov" density="compact">
        <!-- vehicle / devices -->
        <v-col cols="12" lg="5">
          <v-card class="h-100" data-test="dash-vehicle">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.vehicle" size="small" />車両・端末</v-card-title>
            <v-card-text>
              <div class="text-body-1 font-weight-medium">{{ vehicle?.display_name ?? '—' }}</div>
              <div class="text-caption text-medium-emphasis mono mb-2">{{ ov.vehicle_id }}</div>
              <v-divider class="my-2" />
              <div v-if="!vehicle?.devices.length" class="text-medium-emphasis">登録端末はありません</div>
              <div v-for="d in vehicle?.devices ?? []" :key="d.device_id" class="py-1">
                <div class="d-flex align-center flex-wrap ga-2">
                  <span class="mono" :title="d.device_id">端末 {{ short(d.device_id) }}</span>
                  <v-chip v-if="d.revoked" size="x-small" color="error" variant="tonal" label>失効</v-chip>
                  <v-chip v-else size="x-small" variant="tonal" label>登録済み</v-chip>
                  <span v-if="d.agent_version" class="text-caption text-medium-emphasis">Agent {{ d.agent_version }}</span>
                </div>
                <div v-if="d.revoked" class="text-caption text-medium-emphasis">失効日時: {{ fmtDateTime(d.revoked_at, store.displayTz) }}</div>
                <div v-if="d.logger_state" class="text-caption">
                  端末報告: {{ d.logger_state }}（報告時刻 {{ fmtDateTime(d.status_reported_at, store.displayTz) }}・{{ fmtAge(d.status_reported_at, now) }}）
                </div>
                <div v-else-if="!d.revoked" class="text-caption text-medium-emphasis">端末からの状態報告はありません</div>
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- latest -->
        <v-col cols="12" lg="7">
          <v-card class="h-100" data-test="dash-latest">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.clock" size="small" />最終受信</v-card-title>
            <v-card-text>
              <div v-if="!ov.latest.length" class="text-medium-emphasis">受信した観測データはありません</div>
              <v-table v-else density="compact">
                <thead>
                  <tr><th>種別</th><th>区分</th><th>最新観測の受信時刻（サーバー）</th><th>最新観測の取得時刻（端末）</th></tr>
                </thead>
                <tbody>
                  <tr v-for="l in ov.latest" :key="l.sensor_kind + l.data">
                    <td class="font-weight-medium">{{ KIND[l.sensor_kind] ?? l.sensor_kind }}</td>
                    <td><DataClassChip :value="l.data" size="x-small" /></td>
                    <td><span class="text-no-wrap">{{ fmtDateTime(l.last_received_at, store.displayTz) }}</span>
                      <span class="text-caption text-medium-emphasis text-no-wrap">（{{ fmtAge(l.last_received_at, now) }}）</span></td>
                    <td><span class="text-no-wrap">{{ fmtDateTime(l.last_captured_at, store.displayTz) }}</span>
                      <span class="text-caption text-medium-emphasis text-no-wrap">（{{ fmtAge(l.last_captured_at, now) }}）</span></td>
                  </tr>
                </tbody>
              </v-table>
              <div class="text-caption text-medium-emphasis mt-2">
                ※ 種別ごとに取得時刻が最も新しい観測と、その受信時刻です。車両・端末が現在接続中であることを示すものではありません。
                もう一方の区分（実測／合成）は、最新観測から {{ ov.latest_other_class_window_days }} 日以内だけを探します（それより古いものは表示しません）。
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- counts -->
        <v-col cols="12">
          <v-card data-test="dash-counts">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.real" size="small" />件数</v-card-title>
            <v-card-text>
              <v-alert v-if="isEmpty" type="info" variant="tonal" density="compact" class="mb-3">この車両にはまだ記録がありません。</v-alert>
              <div class="count-grid">
                <div v-for="(c, i) in counts" :key="i" class="count-tile">
                  <div class="text-caption text-medium-emphasis d-flex align-center ga-1">
                    {{ c.label }} <DataClassChip v-if="c.cls" :value="c.cls" size="x-small" />
                  </div>
                  <div class="text-h6">{{ fmtNum(c.value, 0) }}</div>
                </div>
                <div v-for="(n, k) in ov.table_row_estimates" :key="k" class="count-tile">
                  <div class="text-caption text-medium-emphasis">推定行数（DB統計） <span class="mono">{{ k }}</span></div>
                  <div class="text-h6">約 {{ fmtNum(n, 0) }}</div>
                </div>
              </div>
              <div class="text-caption text-medium-emphasis mt-2">
                観測レコード数は直近に作成された run だけを対象に、実測と合成を別々に数えています（合算しません。全履歴の集計はDB負荷を避けるため行いません）。推定行数はDBの統計値で、正確な件数ではなく実測・合成の区別もありません。
              </div>
            </v-card-text>
          </v-card>
        </v-col>

        <!-- recent runs -->
        <v-col cols="12">
          <v-card data-test="dash-runs">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2">
              <v-icon :icon="icons.calendar" size="small" />最近の run（{{ Math.min(5, ov.recent_runs.length) }}件）
              <v-spacer />
              <v-btn size="small" variant="text" to="/calendar">カレンダーへ</v-btn>
            </v-card-title>
            <RunsTable :items="ov.recent_runs.slice(0, 5)" />
          </v-card>
        </v-col>

        <!-- parameters -->
        <v-col cols="12">
          <v-card data-test="dash-params">
            <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.analysis" size="small" />パラメーター（{{ ov.parameters.length }}）</v-card-title>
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
