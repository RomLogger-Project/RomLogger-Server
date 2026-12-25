<script setup lang="ts">
// Run list shared by the dashboard, the calendar day list and the range search.
// A table where there is room, cards on phones or when `cards` is set (narrow columns).
import { computed } from 'vue'
import { useDisplay } from 'vuetify'
import type { RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDuration, fmtNum, fmtRange } from '@/shared/time'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import RunCards from '@/shared/components/RunCards.vue'
import RunBadges from '@/shared/components/RunBadges.vue'
import RunActions from '@/shared/components/RunActions.vue'

defineProps<{ items: RunItem[]; loading?: boolean; cards?: boolean }>()
const { mdAndUp } = useDisplay()

const headers = computed(() => [
  { title: '日時', key: 'first_captured_at' },
  { title: '長さ', key: 'duration_s', align: 'end' as const },
  ...(store.testData ? [{ title: '区分', key: 'data_class', sortable: false }] : []),
  { title: 'ECU', key: 'ecu_observations', align: 'end' as const },
  { title: 'GNSS', key: 'gnss_observations', align: 'end' as const },
  { title: 'IMU', key: 'imu_observations', align: 'end' as const },
  { title: '欠測', key: 'gap_records', align: 'end' as const },
  { title: '', key: 'badges', sortable: false },
  { title: '', key: 'actions', sortable: false },
])
</script>

<template>
  <RunCards v-if="cards || !mdAndUp" :items="items" data-test="runs-table" />
  <v-data-table v-else :headers="headers" :items="items" item-value="run_id" :loading="loading" density="compact" :mobile="false"
                :items-per-page="-1" hide-default-footer class="runs-table" data-test="runs-table">
    <template #item.first_captured_at="{ item }">
      <span class="text-no-wrap">{{ fmtRange(item.first_captured_at, item.last_captured_at, store.displayTz) }}</span>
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
    <template #item.badges="{ item }"><RunBadges :run="item" /></template>
    <template #item.actions="{ item }"><RunActions :run-id="item.run_id" size="x-small" class="py-1 flex-nowrap" /></template>
    <template #no-data>記録はありません</template>
  </v-data-table>
</template>

<style scoped>
.runs-table :deep(td), .runs-table :deep(th) { padding-inline: 8px !important; }
.runs-table :deep(td:first-child), .runs-table :deep(th:first-child) { padding-inline-start: 16px !important; }
</style>
