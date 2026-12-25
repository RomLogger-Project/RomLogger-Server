<script setup lang="ts">
// Runs as compact cards: phones, and places too narrow for the table.
import type { RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDuration, fmtNum, fmtRange } from '@/shared/time'
import DataClassChip from '@/shared/components/DataClassChip.vue'
import RunBadges from '@/shared/components/RunBadges.vue'
import RunActions from '@/shared/components/RunActions.vue'

defineProps<{ items: RunItem[] }>()
</script>

<template>
  <div class="px-4 pb-3" data-test="runs-cards">
    <div v-for="r in items" :key="r.run_id" class="run-card py-3" data-test="run-card">
      <div class="d-flex flex-wrap align-center ga-2">
        <span class="text-body-2 font-weight-medium">{{ fmtRange(r.first_captured_at, r.last_captured_at, store.displayTz) }}</span>
        <span class="text-body-2 text-medium-emphasis">{{ fmtDuration(r.duration_s) }}</span>
        <DataClassChip :value="r.data_class" size="x-small" />
        <RunBadges :run="r" />
      </div>
      <div class="text-caption text-medium-emphasis mt-1">
        ECU {{ fmtNum(r.ecu_observations, 0) }} ・ GNSS {{ fmtNum(r.gnss_observations, 0) }} ・ IMU {{ fmtNum(r.imu_observations, 0) }}
        ・ <span :class="{ 'text-warning': r.gap_records }">欠測 {{ fmtNum(r.gap_records, 0) }}</span>
      </div>
      <RunActions :run-id="r.run_id" size="small" class="mt-2" />
    </div>
    <div v-if="!items.length" class="text-body-2 text-medium-emphasis py-3">記録はありません</div>
  </div>
</template>

<style scoped>
.run-card + .run-card { border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); }
</style>
