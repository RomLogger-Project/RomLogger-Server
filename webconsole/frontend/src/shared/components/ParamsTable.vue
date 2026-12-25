<script setup lang="ts">
import { tx } from '@/shared/i18n'
import type { Parameter } from '@/shared/api'
import { icons } from '@/shared/icons'

defineProps<{ items: Parameter[]; pageSize?: number }>()

const headers = [
  { title: 'ID', key: 'parameter_id' },
  { title: tx('common.name2'), key: 'name' },
  { title: tx('common.unit'), key: 'unit' },
  { title: tx('common.type'), key: 'sensor_kind' },
  { title: '', key: 'unit_conflict', sortable: false },
]
const KIND: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: 'IMU' }
</script>

<template>
  <v-data-table :headers="headers" :items="items" item-value="parameter_id" density="compact" :mobile="false"
                :items-per-page="pageSize ?? 10" :items-per-page-options="[10, 25, 50, -1]" :hide-default-footer="items.length <= (pageSize ?? 10)">
    <template #item.parameter_id="{ item }"><span class="mono text-no-wrap">{{ item.parameter_id }}</span></template>
    <template #item.name="{ item }"><div style="min-width: 150px">{{ item.name ?? tx('common.noName') }}</div></template>
    <template #item.unit="{ item }">{{ item.unit ?? '—' }}</template>
    <template #item.sensor_kind="{ item }">{{ KIND[item.sensor_kind] ?? item.sensor_kind }}</template>
    <template #item.unit_conflict="{ item }">
      <div class="d-flex flex-wrap ga-1">
        <v-chip v-if="item.unit_conflict" size="x-small" color="warning" variant="tonal" label :prepend-icon="icons.error"
                :title="tx('common.unitsDifferBetweenRecordings')">
          {{ tx('common.multipleUnits', { units: item.units_seen.map((u) => u ?? tx('common.none')).join(' / ') }) }}
        </v-chip>
        <v-chip v-if="item.is_position" size="x-small" color="info" variant="tonal" label>{{ tx('common.position') }}</v-chip>
      </div>
    </template>
    <template #no-data>{{ tx('common.noParameters') }}</template>
  </v-data-table>
</template>
