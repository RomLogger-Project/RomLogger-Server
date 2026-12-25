<script setup lang="ts">
// RomRaider logger definition of one vehicle (logger_definition_delivery_v1.md §4).
// The file is sent as its original bytes; its content is never shown or kept here.
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref } from 'vue'
import { vehiclesApi, type DefinitionOverview } from '../api'
import { adminErrorMessage, checkDefinitionFile, DEFINITION_STATE, toBase64 } from '../rules'
import { deviceName } from '@/shared/deviceName'
import { fmtDateTime, fmtNum } from '@/shared/time'
import { store } from '@/shared/store'
import StateBlock from '@/shared/components/StateBlock.vue'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ vehicleId: string }>()

const overview = ref<DefinitionOverview | null>(null)
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const busy = ref(false)
const removeOpen = ref(false)
const picker = ref<HTMLInputElement | null>(null)
const definition = computed(() => overview.value?.definition ?? null)

async function load() {
  try { overview.value = await vehiclesApi.getDefinition(props.vehicleId); loadError.value = null } catch (e) { loadError.value = adminErrorMessage(e) }
}
onMounted(load)

async function run(action: () => Promise<string>) {
  if (busy.value) return
  busy.value = true; error.value = null; notice.value = null
  try { notice.value = await action() } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
  await load()
}

async function onPicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = '' // the same file can be picked again
  if (!file) return
  const problem = checkDefinitionFile(file)
  if (problem) { error.value = problem; notice.value = null; return }
  await run(async () => {
    const content = toBase64(new Uint8Array(await file.arrayBuffer()))
    const r = await vehiclesApi.registerDefinition(props.vehicleId, file.name, content)
    return r.status === 'registered'
      ? tx('vehicles.theDefinitionXmlWasRegistered')
      : tx('vehicles.theSameContentIsAlready')
  })
}

async function remove() {
  const current = definition.value
  if (!current) return
  await run(async () => {
    await vehiclesApi.removeDefinition(props.vehicleId, current.sha256)
    return tx('vehicles.theDefinitionXmlWasDeleted')
  })
  removeOpen.value = false
}
</script>

<template>
  <v-card data-test="definition-card">
    <v-card-title class="text-title-medium">{{ tx('vehicles.loggerDefinitionXml') }}</v-card-title>
    <v-card-text>
      <p class="text-caption text-medium-emphasis mb-2">{{ tx('vehicles.whenYouRegisterARomraider') }}</p>
      <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-2" data-test="definition-notice" @click:close="notice = null">{{ notice }}</v-alert>
      <ErrorAlert :message="error" @close="error = null" />
      <StateBlock :loading="!overview && !loadError" :error="loadError">
        <v-table v-if="definition" density="compact" class="mb-2" data-test="definition-table">
          <tbody>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.fileName') }}</th><td class="text-break">{{ definition.file_label }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.definitionVersion') }}</th><td>{{ definition.definition_version ?? tx('vehicles.notStated') }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.size') }}</th><td>{{ tx('vehicles.bytes', { size: fmtNum(definition.size_bytes, 0) }) }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.fingerprintLast12Digits') }}</th><td class="mono" :title="definition.sha256" data-test="definition-fingerprint">{{ definition.sha256.slice(-12) }}</td></tr>
            <tr><th class="text-left text-no-wrap">{{ tx('vehicles.registeredAt') }}</th><td>{{ fmtDateTime(definition.registered_at, store.displayTz) }}</td></tr>
            <tr v-for="d in overview?.devices" :key="d.device_id" data-test="definition-device" :data-state="d.state">
              <th class="text-left text-no-wrap">{{ tx('common.device') }} <span :title="d.device_id">{{ deviceName(d.device_id) }}</span></th>
              <td>
                <v-chip size="small" variant="tonal" :color="DEFINITION_STATE[d.state].color">{{ DEFINITION_STATE[d.state].label }}</v-chip>
                <span v-if="d.reported_at" class="text-caption text-medium-emphasis ml-2">{{ fmtDateTime(d.reported_at, store.displayTz) }}</span>
              </td>
            </tr>
          </tbody>
        </v-table>
        <p v-else class="text-body-2 mb-2" data-test="definition-none">{{ tx('vehicles.notRegisteredYet') }}</p>
        <input ref="picker" type="file" accept=".xml,application/xml,text/xml" hidden data-test="definition-file" @change="onPicked">
        <div class="d-flex flex-wrap ga-2">
          <v-btn color="primary" variant="flat" :loading="busy" data-test="definition-pick" @click="picker?.click()">{{ definition ? tx('vehicles.replaceXml') : tx('vehicles.registerXml') }}</v-btn>
          <v-btn v-if="definition" variant="tonal" color="warning" :disabled="busy" data-test="definition-remove" @click="removeOpen = true">{{ tx('common.delete') }}</v-btn>
        </div>
      </StateBlock>
    </v-card-text>

    <v-dialog v-model="removeOpen" max-width="480" :persistent="busy">
      <v-card :title="tx('vehicles.deleteTheDefinitionXml')">
        <v-card-text>{{ tx('vehicles.deletesItFromTheServer') }}</v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" @click="removeOpen = false">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="error" variant="flat" :loading="busy" data-test="definition-remove-submit" @click="remove">{{ tx('vehicles.delete') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-card>
</template>
