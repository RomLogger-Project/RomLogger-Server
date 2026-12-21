<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, type RunDetail } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDateTime, fmtDuration, fmtNum } from '@/shared/time'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import ParamsTable from '@/shared/components/ParamsTable.vue'

const route = useRoute()
const runId = computed(() => String(route.params.runId ?? ''))
const loading = ref(false)
const error = ref<string | null>(null)
const run = ref<RunDetail | null>(null)

async function load() {
  if (!store.vehicleId || !runId.value) return
  const id = runId.value
  loading.value = true; error.value = null; run.value = null
  try { const r = await api.run(store.vehicleId, id); if (id === runId.value) run.value = r }
  catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
watch(runId, load, { immediate: true })

const tz = computed(() => store.displayTz)
const short = (id: string | null) => (id ? id.slice(0, 8) : '—')
const KIND: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: 'IMU' }
const receivedSpan = computed(() => {
  const r = run.value
  if (!r?.first_received_at || !r.last_received_at) return null
  return (Date.parse(r.last_received_at) - Date.parse(r.first_received_at)) / 1000
})
/** How far behind the capture the last record was received (upload delay hint). */
const receiveLag = computed(() => {
  const r = run.value
  return r?.last_received_at ? (Date.parse(r.last_received_at) - Date.parse(r.last_captured_at)) / 1000 : null
})
const hiddenClass = computed(() => {
  const r = run.value
  if (!r) return null
  if (r.data_class === 'synthetic_only' && store.dataClass === 'real') return '合成'
  if (r.data_class === 'real_only' && store.dataClass === 'synthetic') return '実測'
  return null
})
const segHeaders = [
  { title: '種別', key: 'sensor_kind', nowrap: true },
  { title: 'プロファイル改訂', key: 'profile_revision_id', nowrap: true },
  { title: '最初', key: 'first_captured_at' },
  { title: '最後', key: 'last_captured_at' },
  { title: '観測数', key: 'observations', align: 'end' as const, nowrap: true },
]
const markHeaders = [
  { title: '種類', key: 'kind' },
  { title: 'event_type', key: 'event_type' },
  { title: '時刻', key: 'captured_at' },
  { title: '区分', key: 'data', sortable: false },
]
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <v-btn size="small" variant="text" :prepend-icon="icons.prev" :to="run ? { path: '/calendar', query: { month: run.local_start_date.slice(0, 7), date: run.local_start_date } } : '/calendar'">カレンダー</v-btn>
      <div class="text-h6">run 詳細</div>
      <span class="mono text-caption text-medium-emphasis" style="word-break: break-all">{{ runId }}</span>
    </div>

    <StateBlock :loading="loading" :error="error" :empty="!run" empty-text="run が見つかりません">
      <template v-if="run">
        <div class="d-flex flex-wrap ga-2 mb-3">
          <v-btn color="primary" :prepend-icon="icons.analysis" :to="{ path: '/analysis', query: { run: run.run_id } }" data-test="run-action-analysis">解析</v-btn>
          <v-btn :prepend-icon="icons.trips" :to="{ path: '/trips', query: { run: run.run_id } }" data-test="run-action-trips">走行履歴</v-btn>
          <v-btn :prepend-icon="icons.export" :to="{ path: '/export', query: { run: run.run_id } }" data-test="run-action-export">CSV</v-btn>
        </div>

        <v-alert v-if="hiddenClass" type="info" variant="tonal" density="compact" class="mb-3" data-test="run-class-hint">
          この run は{{ hiddenClass }}データのみです。現在の表示区分は「{{ store.dataClass === 'real' ? '実測' : '合成' }}」のため、解析・走行履歴では値が表示されません。
          画面上部の切替で「{{ hiddenClass }}」を選ぶと表示できます（実測と合成は自動では混ぜません）。
        </v-alert>
        <v-alert v-if="run.empty" type="warning" variant="tonal" density="compact" class="mb-3">この run には観測レコードがありません。</v-alert>

        <v-row density="compact">
          <v-col cols="12" md="6">
            <v-card class="h-100" data-test="run-summary">
              <v-card-title class="text-subtitle-1 d-flex align-center flex-wrap ga-2">
                概要 <DataClassChip :value="run.data_class" />
                <v-chip v-if="run.spans_midnight" size="small" color="info" variant="tonal" label data-test="badge-midnight">日跨ぎ {{ run.local_start_date }} → {{ run.local_end_date }}</v-chip>
                <v-chip v-if="run.overlaps_with.length" size="small" color="warning" variant="tonal" label data-test="badge-overlap">重複 {{ run.overlaps_with.length }}</v-chip>
              </v-card-title>
              <v-card-text>
                <dl class="kv">
                  <dt>開始（取得時刻）</dt><dd>{{ fmtDateTime(run.first_captured_at, tz) }}</dd>
                  <dt>終了（取得時刻）</dt><dd>{{ fmtDateTime(run.last_captured_at, tz) }}</dd>
                  <dt>長さ</dt><dd>{{ fmtDuration(run.duration_s) }}</dd>
                  <dt>暦日（{{ tz }}）</dt><dd>{{ run.local_start_date }}<template v-if="run.spans_midnight"> → {{ run.local_end_date }}</template></dd>
                  <dt>受信開始</dt><dd>{{ fmtDateTime(run.first_received_at, tz) }}</dd>
                  <dt>受信終了</dt><dd>{{ fmtDateTime(run.last_received_at, tz) }}</dd>
                  <dt>受信にかかった時間</dt><dd>{{ fmtDuration(receivedSpan) }}
                    <span v-if="receiveLag !== null" class="text-caption text-medium-emphasis">（最終レコードの受信は取得の {{ fmtDuration(receiveLag) }} 後）</span></dd>
                  <dt>端末</dt><dd class="mono" :title="run.device_id">{{ short(run.device_id) }}</dd>
                  <dt>source_kind</dt><dd>{{ run.source_kinds.join(', ') || '—' }}</dd>
                </dl>
                <div class="text-caption text-medium-emphasis mt-2">時刻は {{ tz }} 表示（保存はUTC）。取得時刻＝端末側、受信時刻＝サーバー側。</div>
              </v-card-text>
            </v-card>
          </v-col>

          <v-col cols="12" md="6">
            <v-card class="h-100" data-test="run-counts">
              <v-card-title class="text-subtitle-1">件数</v-card-title>
              <v-card-text>
                <dl class="kv">
                  <dt>観測 <DataClassChip value="real" size="x-small" /></dt><dd>{{ fmtNum(run.real_observations, 0) }}</dd>
                  <dt>観測 <DataClassChip value="synthetic" size="x-small" /></dt><dd>{{ fmtNum(run.synthetic_observations, 0) }}</dd>
                  <dt>ECU</dt><dd>{{ fmtNum(run.ecu_observations, 0) }}</dd>
                  <dt>GNSS</dt><dd>{{ fmtNum(run.gnss_observations, 0) }}</dd>
                  <dt>IMU</dt><dd>{{ fmtNum(run.imu_observations, 0) }}</dd>
                  <dt>欠測(gap)記録</dt><dd>{{ fmtNum(run.gap_records, 0) }}</dd>
                  <dt>イベント記録</dt><dd>{{ fmtNum(run.event_records, 0) }}</dd>
                </dl>
                <template v-if="run.overlaps_with.length">
                  <v-divider class="my-2" />
                  <div class="text-body-2 mb-1">同じ時間帯に重なる run（別々に扱い、合成しません）:</div>
                  <div class="d-flex flex-wrap ga-2">
                    <v-btn v-for="o in run.overlaps_with" :key="o" size="small" variant="outlined" class="mono" :to="'/runs/' + o" data-test="overlap-link">{{ short(o) }}</v-btn>
                  </div>
                </template>
              </v-card-text>
            </v-card>
          </v-col>

          <v-col cols="12" lg="6">
            <v-card data-test="run-segments">
              <v-card-title class="text-subtitle-1">セグメント（{{ run.segments.length }}）</v-card-title>
              <v-data-table :headers="segHeaders" :items="run.segments" item-value="segment_id" density="compact" :items-per-page="-1" hide-default-footer mobile-breakpoint="sm">
                <template #item.sensor_kind="{ item }">{{ item.sensor_kind ? KIND[item.sensor_kind] ?? item.sensor_kind : '—' }}</template>
                <template #item.profile_revision_id="{ item }"><span class="mono" :title="item.profile_revision_id ?? ''">{{ short(item.profile_revision_id) }}</span></template>
                <template #item.first_captured_at="{ item }"><span class="text-no-wrap">{{ fmtDateTime(item.first_captured_at, tz) }}</span></template>
                <template #item.last_captured_at="{ item }"><span class="text-no-wrap">{{ fmtDateTime(item.last_captured_at, tz) }}</span></template>
                <template #item.observations="{ item }">{{ fmtNum(item.observations, 0) }}</template>
                <template #no-data>セグメントはありません</template>
              </v-data-table>
            </v-card>
          </v-col>

          <v-col cols="12" lg="6">
            <v-card data-test="run-markers">
              <v-card-title class="text-subtitle-1">欠測・イベント（{{ run.markers.length }}）</v-card-title>
              <v-data-table :headers="markHeaders" :items="run.markers" item-value="record_id" density="compact" mobile-breakpoint="sm"
                            :items-per-page="25" :hide-default-footer="run.markers.length <= 25">
                <template #item.kind="{ item }">
                  <v-chip size="x-small" :color="item.kind === 'gap' ? 'warning' : 'info'" variant="tonal" label>{{ item.kind === 'gap' ? '欠測 gap' : 'イベント' }}</v-chip>
                </template>
                <template #item.event_type="{ item }"><span class="mono">{{ item.event_type ?? '—' }}</span></template>
                <template #item.captured_at="{ item }"><span class="text-no-wrap">{{ fmtDateTime(item.captured_at, tz) }}</span></template>
                <template #item.data="{ item }"><DataClassChip :value="item.data" size="x-small" /></template>
                <template #no-data>欠測・イベントの記録はありません</template>
              </v-data-table>
              <div class="px-4 py-2 text-caption text-medium-emphasis">欠測(gap)区間は値を0で埋めず、グラフでも線をつなぎません。</div>
            </v-card>
          </v-col>

          <v-col cols="12">
            <v-card data-test="run-params">
              <v-card-title class="text-subtitle-1 text-wrap">この run で宣言されたパラメーター（{{ run.parameters.length }}）</v-card-title>
              <ParamsTable :items="run.parameters" :page-size="25" />
            </v-card>
          </v-col>
        </v-row>
      </template>
    </StateBlock>
  </div>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 4px 16px; margin: 0; }
.kv dt { opacity: 0.75; font-size: 0.875rem; display: flex; align-items: center; gap: 4px; }
.kv dd { margin: 0; }
</style>
