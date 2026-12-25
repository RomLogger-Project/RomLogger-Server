<script setup lang="ts">
// Device revocation with an explicit confirmation. The server checks the same ID
// again (confirm_device_id), so a stale dialog cannot revoke a different device.
import { tx } from '@/shared/i18n'
import { ref, watch } from 'vue'
import { vehiclesApi, type AdminDevice, type RevokeDeviceResult } from '../api'
import { adminErrorMessage } from '../rules'
import { fmtDateTime } from '@/shared/time'
import { store } from '@/shared/store'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ device: AdminDevice | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ revoked: [result: RevokeDeviceResult] }>()

const understood = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
watch(open, (o) => { if (o) { understood.value = false; error.value = null; busy.value = false } })

async function revoke() {
  if (!props.device || !understood.value || busy.value) return
  busy.value = true; error.value = null
  try {
    const r = await vehiclesApi.revokeDevice(props.device.device_id)
    emit('revoked', r)
    open.value = false
  } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="520" :persistent="busy">
    <v-card v-if="device" :title="tx('vehicles.disableDevice')" data-test="revoke-dialog">
      <v-card-text>
        <v-table density="compact" class="mb-3">
          <tbody>
            <tr><th class="text-left text-no-wrap">{{ tx('common.vehicle') }}</th><td>{{ device.vehicle_display_name }}</td></tr>
            <tr v-if="device.display_name"><th class="text-left text-no-wrap">{{ tx('vehicles.deviceName') }}</th><td>{{ device.display_name }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.deviceId') }}</th><td class="mono text-caption" data-test="revoke-device-id">{{ device.device_id }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.registeredAt') }}</th><td>{{ fmtDateTime(device.created_at, store.displayTz) }}</td></tr>
          </tbody>
        </v-table>
        <v-alert type="warning" variant="tonal" density="compact" class="mb-2">
          {{ tx('vehicles.thisDeviceWillNoLonger') }}
        </v-alert>
        <v-checkbox v-model="understood" density="compact" hide-details :label="tx('vehicles.iUnderstandThatThisCannot')"
                    data-test="revoke-understood" />
        <ErrorAlert :message="error" @close="error = null" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="error" variant="flat" :loading="busy" :disabled="!understood" data-test="revoke-submit" @click="revoke">{{ tx('vehicles.disable') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
