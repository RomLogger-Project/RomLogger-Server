<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { ref } from 'vue'
import { vehiclesApi, type AdminDevice } from '../api'
import { adminErrorMessage, DEVICE_STATE } from '../rules'
import { shortId } from '@/shared/deviceName'
import { fmtAge, fmtDateTime } from '@/shared/time'
import { store } from '@/shared/store'
import DeviceNameDialog from './DeviceNameDialog.vue'

defineProps<{ devices: AdminDevice[]; showVehicle?: boolean }>()
const emit = defineEmits<{ revoke: [device: AdminDevice]; changed: [] }>()
const busy = ref<string | null>(null)
const error = ref<string | null>(null)
const nameOpen = ref(false)
const nameTarget = ref<AdminDevice | null>(null)
function openName(d: AdminDevice) { nameTarget.value = d; nameOpen.value = true }

async function permit(d: AdminDevice, allowed: boolean) {
  busy.value = d.device_id; error.value = null
  try { await vehiclesApi.setRemoteChanges(d.device_id, allowed) } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = null }
  emit('changed')
}
</script>

<template>
  <v-alert v-if="error" type="error" variant="tonal" density="compact" closable class="mb-2" data-test="device-error" @click:close="error = null">{{ error }}</v-alert>
  <v-table density="comfortable" data-test="devices-table">
    <thead class="text-no-wrap">
      <tr>
        <th>{{ tx('common.device') }}</th>
        <th v-if="showVehicle">{{ tx('common.vehicle') }}</th>
        <th>{{ tx('common.status') }}</th>
        <th>{{ tx('common.registered') }}</th>
        <th>{{ tx('vehicles.lastContact') }}</th>
        <th>{{ tx('vehicles.lastRecording') }}</th>
        <th>{{ tx('vehicles.remoteChanges') }}</th>
        <th />
      </tr>
    </thead>
    <tbody>
      <tr v-for="d in devices" :key="d.device_id" :data-test="'device-row-' + d.device_id" :data-state="d.state">
        <td class="py-1" :title="d.device_id">
          <div v-if="d.display_name" class="device-name" data-test="device-name">{{ d.display_name }}</div>
          <span class="mono" :class="{ 'text-caption text-medium-emphasis': d.display_name }">{{ shortId(d.device_id) }}</span>
          <v-btn size="small" variant="text" density="compact" :data-test="'device-rename-' + d.device_id" @click="openName(d)">{{ d.display_name ? tx('vehicles.changeName') : tx('vehicles.addName') }}</v-btn>
        </td>
        <td v-if="showVehicle"><router-link :to="'/vehicles/' + d.vehicle_id">{{ d.vehicle_display_name }}</router-link></td>
        <td>
          <v-chip size="small" label variant="tonal" :color="DEVICE_STATE[d.state].color">{{ DEVICE_STATE[d.state].label }}</v-chip>
          <div v-if="d.revoked_at" class="text-caption text-medium-emphasis">{{ fmtDateTime(d.revoked_at, store.displayTz, false) }}</div>
        </td>
        <td class="text-no-wrap">{{ fmtDateTime(d.created_at, store.displayTz, false) }}</td>
        <td class="text-no-wrap">
          <template v-if="d.last_status_at">{{ fmtDateTime(d.last_status_at, store.displayTz, false) }}<div class="text-caption text-medium-emphasis">{{ fmtAge(d.last_status_at) }}</div></template>
          <span v-else class="text-medium-emphasis">{{ tx('vehicles.never') }}</span>
        </td>
        <td class="text-no-wrap">
          <template v-if="d.last_run_at">{{ fmtDateTime(d.last_run_at, store.displayTz, false) }}</template>
          <span v-else class="text-medium-emphasis">{{ tx('common.no') }}</span>
        </td>
        <td class="text-no-wrap">
          <v-switch v-if="d.state === 'active'" :model-value="d.plan_delivery === 'simulated'" color="primary" density="compact" hide-details :loading="busy === d.device_id" :disabled="!!busy"
                    :label="d.plan_delivery === 'simulated' ? tx('vehicles.allowed') : tx('vehicles.notAllowed')" :data-test="'device-remote-' + d.device_id" @update:model-value="permit(d, !!$event)" />
          <span v-else class="text-medium-emphasis">—</span>
        </td>
        <td class="text-right">
          <v-btn v-if="d.state === 'active'" size="small" color="error" variant="text" :data-test="'device-revoke-' + d.device_id"
                 @click="$emit('revoke', d)">{{ tx('vehicles.disable') }}</v-btn>
        </td>
      </tr>
    </tbody>
  </v-table>
  <DeviceNameDialog v-model="nameOpen" :device="nameTarget" @saved="emit('changed')" />
</template>

<style scoped>
.device-name { min-width: 8em; overflow-wrap: anywhere; }
</style>
