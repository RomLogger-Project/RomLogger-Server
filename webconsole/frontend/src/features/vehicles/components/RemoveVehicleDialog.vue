<script setup lang="ts">
// Takes a vehicle off the lists. The server checks the same ID again (confirm_vehicle_id).
import { tx } from '@/shared/i18n'
import { ref, watch } from 'vue'
import { vehiclesApi, type AdminVehicle } from '../api'
import { adminErrorMessage } from '../rules'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ vehicle: AdminVehicle | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ removed: [vehicle: AdminVehicle] }>()

const busy = ref(false)
const error = ref<string | null>(null)
watch(open, (o) => { if (o) { error.value = null; busy.value = false } })

async function remove() {
  if (!props.vehicle || busy.value) return
  busy.value = true; error.value = null
  try {
    await vehiclesApi.removeVehicle(props.vehicle.vehicle_id)
    emit('removed', props.vehicle)
    open.value = false
  } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="520" :persistent="busy">
    <v-card v-if="vehicle" :title="tx('vehicles.removeVehicle')" data-test="remove-dialog">
      <v-card-text>
        <p class="text-subtitle-1 mb-2" data-test="remove-name">{{ vehicle.display_name }}</p>
        <p class="text-body-2 mb-3">{{ tx('vehicles.removeKeepsTheData') }}</p>
        <v-alert v-if="vehicle.devices.active" type="warning" variant="tonal" density="compact" class="mb-2" data-test="remove-devices">
          {{ tx('vehicles.removeDisablesDevices', { count: vehicle.devices.active }) }}
        </v-alert>
        <ErrorAlert :message="error" @close="error = null" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="error" variant="flat" :loading="busy" data-test="remove-submit" @click="remove">{{ tx('vehicles.remove') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
