<script setup lang="ts">
import type { Parameter } from '../../lib/api'
import { icons } from '../../lib/icons'

defineProps<{ items: Parameter[]; pageSize?: number }>()

const headers = [
  { title: 'ID', key: 'parameter_id' },
  { title: '名称', key: 'name' },
  { title: '単位', key: 'unit' },
  { title: '種別', key: 'sensor_kind' },
  { title: 'capability', key: 'capability' },
  { title: '注意', key: 'unit_conflict', sortable: false },
]
const KIND: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: 'IMU' }
</script>

<template>
  <v-data-table :headers="headers" :items="items" item-value="parameter_id" density="compact" :mobile="false"
                :items-per-page="pageSize ?? 10" :items-per-page-options="[10, 25, 50, -1]" :hide-default-footer="items.length <= (pageSize ?? 10)">
    <template #item.parameter_id="{ item }"><span class="mono text-no-wrap">{{ item.parameter_id }}</span></template>
    <template #item.name="{ item }"><div style="min-width: 150px">{{ item.name ?? '（名称なし）' }}</div></template>
    <template #item.unit="{ item }">{{ item.unit ?? '—' }}</template>
    <template #item.sensor_kind="{ item }">{{ KIND[item.sensor_kind] ?? item.sensor_kind }}</template>
    <template #item.capability="{ item }"><span class="text-caption">{{ item.capability ?? '—' }}</span></template>
    <template #item.unit_conflict="{ item }">
      <div class="d-flex flex-wrap ga-1">
        <v-chip v-if="item.unit_conflict" size="x-small" color="warning" variant="tonal" label :prepend-icon="icons.error"
                :title="'単位がプロファイル改訂間で異なります: ' + item.units_seen.map((u) => u ?? '（なし）').join(' / ')">
          単位不一致: {{ item.units_seen.map((u) => u ?? '（なし）').join(' / ') }}
        </v-chip>
        <v-chip v-if="item.is_position" size="x-small" color="info" variant="tonal" label>位置情報</v-chip>
      </div>
    </template>
    <template #no-data>パラメーター定義がありません</template>
  </v-data-table>
</template>
