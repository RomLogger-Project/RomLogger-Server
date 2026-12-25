<script setup lang="ts">
// Give a device a name, change it, or clear it (an empty field shows the ID again).
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { vehiclesApi, type AdminDevice } from '../api'
import { adminErrorMessage, checkDisplayName, DISPLAY_NAME_MAX } from '../rules'
import { loadVehicles } from '@/shared/store'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ device: AdminDevice | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [] }>()

const name = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const empty = computed(() => !name.value.trim())
const check = computed(() => checkDisplayName(name.value))
const unchanged = computed(() => name.value.trim() === (props.device?.display_name ?? ''))

watch(open, (o) => { if (o) { name.value = props.device?.display_name ?? ''; error.value = null; busy.value = false } })

async function save() {
  if (!props.device || unchanged.value || busy.value || (!empty.value && !check.value.ok)) return
  busy.value = true; error.value = null
  try {
    await vehiclesApi.renameDevice(props.device.device_id, empty.value ? null : name.value.trim())
    await loadVehicles() // other pages show the name too
    emit('saved')
    open.value = false
  } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="480" :persistent="busy">
    <v-card v-if="device" :title="tx('vehicles.deviceName')" data-test="device-name-dialog">
      <v-card-text>
        <v-text-field v-model="name" :label="tx('vehicles.deviceName')" :counter="DISPLAY_NAME_MAX" autofocus
                      :error-messages="!empty && !check.ok ? [check.message] : []"
                      data-test="device-name-input" @keyup.enter="save" />
        <div class="text-caption text-medium-emphasis">{{ tx('vehicles.deviceId') }} <span class="mono">{{ device.device_id }}</span></div>
        <ErrorAlert :message="error" @close="error = null" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" :disabled="unchanged" data-test="device-name-save" @click="save">{{ tx('common.save') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
