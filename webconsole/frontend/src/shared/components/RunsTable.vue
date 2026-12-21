<script setup lang="ts">
// Run list shared by the dashboard, the calendar day list and the range search.
import type { RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDateTime, fmtDuration, fmtNum } from '@/shared/time'
import { icons } from '@/shared/icons'
import DataClassChip from '@/shared/components/DataClassChip.vue'

defineProps<{ items: RunItem[]; loading?: boolean }>()

const headers = [
  { title: '開始', key: 'first_captured_at' },
  { title: '終了', key: 'last_captured_at' },
  { title: '長さ', key: 'duration_s', align: 'end' as const },
  { title: '区分', key: 'data_class', sortable: false },
  { title: 'ECU', key: 'ecu_observations', align: 'end' as const },
  { title: 'GNSS', key: 'gnss_observations', align: 'end' as const },
  { title: 'IMU', key: 'imu_observations', align: 'end' as const },
  { title: '欠測', key: 'gap_records', align: 'end' as const },
  { title: '注記', key: 'badges', sortable: false },
  { title: '操作', key: 'actions', sortable: false },
]
</script>

<template>
  <v-data-table :headers="headers" :items="items" item-value="run_id" :loading="loading" density="compact"
                :items-per-page="-1" hide-default-footer mobile-breakpoint="sm" class="runs-table" data-test="runs-table">
    <template #item.first_captured_at="{ item }">
      <span class="text-no-wrap">{{ fmtDateTime(item.first_captured_at, store.displayTz) }}</span>
    </template>
    <template #item.last_captured_at="{ item }">
      <span class="text-no-wrap">{{ fmtDateTime(item.last_captured_at, store.displayTz) }}</span>
    </template>
    <template #item.duration_s="{ item }"><span class="text-no-wrap">{{ fmtDuration(item.duration_s) }}</span></template>
    <template #item.data_class="{ item }"><DataClassChip :value="item.data_class" size="x-small" /></template>
    <template #item.ecu_observations="{ item }">{{ fmtNum(item.ecu_observations, 0) }}</template>
    <template #item.gnss_observations="{ item }">{{ fmtNum(item.gnss_observations, 0) }}</template>
    <template #item.imu_observations="{ item }">{{ fmtNum(item.imu_observations, 0) }}</template>
    <template #item.gap_records="{ item }">
      <v-chip v-if="item.gap_records" size="x-small" color="warning" variant="tonal" label>{{ item.gap_records }}</v-chip>
      <span v-else class="text-medium-emphasis">0</span>
    </template>
    <template #item.badges="{ item }">
      <div class="d-flex flex-wrap ga-1">
        <v-chip v-if="item.spans_midnight" size="x-small" color="info" variant="tonal" label data-test="badge-midnight"
                :title="'開始日と終了日が異なります（' + store.displayTz + '）'">
          日跨ぎ {{ item.local_start_date.slice(5) }}→{{ item.local_end_date.slice(5) }}
        </v-chip>
        <v-chip v-if="item.overlaps_with.length" size="x-small" color="warning" variant="tonal" label data-test="badge-overlap"
                title="同じ時間帯に別の run があります">
          重複 {{ item.overlaps_with.length }}
        </v-chip>
      </div>
    </template>
    <template #item.actions="{ item }">
      <div class="d-flex flex-wrap ga-1 py-1">
        <v-btn size="x-small" color="primary" :to="'/runs/' + item.run_id" data-test="run-action-detail">詳細</v-btn>
        <v-btn size="x-small" :prepend-icon="icons.analysis" :to="{ path: '/analysis', query: { run: item.run_id } }" data-test="run-action-analysis">解析</v-btn>
        <v-btn size="x-small" :prepend-icon="icons.trips" :to="{ path: '/trips', query: { run: item.run_id } }" data-test="run-action-trips">走行</v-btn>
        <v-btn size="x-small" :prepend-icon="icons.export" :to="{ path: '/export', query: { run: item.run_id } }" data-test="run-action-export">CSV</v-btn>
      </div>
    </template>
    <template #no-data>該当する run はありません</template>
  </v-data-table>
</template>

<style scoped>
.runs-table :deep(td), .runs-table :deep(th) { padding-inline: 8px !important; }
</style>
