<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { isUuid, vehiclesApi, type AdminDevice, type AdminVehicle, type DeviceState, type RevokeDeviceResult } from '../api'
import { adminErrorMessage } from '../rules'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from '../components/AdminGate.vue'
import SectionTabs from '../components/SectionTabs.vue'
import DevicesTable from '../components/DevicesTable.vue'
import RevokeDeviceDialog from '../components/RevokeDeviceDialog.vue'

const route = useRoute()
const router = useRouter()
const STATES = [{ value: 'all', title: tx('common.all') }, { value: 'active', title: tx('common.active') }, { value: 'revoked', title: tx('common.disabled') }]
const qState = String(route.query.state ?? 'all')
const state = ref<DeviceState | 'all'>((['all', 'active', 'revoked'].includes(qState) ? qState : 'all') as DeviceState | 'all')
const qVehicle = String(route.query.vehicle ?? '')
const vehicleId = ref<string | null>(isUuid(qVehicle) ? qVehicle : null)

const vehicles = ref<AdminVehicle[]>([])
const devices = ref<AdminDevice[]>([])
const loading = ref(false)
const loadError = ref<string | null>(null)
const notice = ref<string | null>(null)
const revokeOpen = ref(false)
const revokeTarget = ref<AdminDevice | null>(null)
const vehicleItems = computed(() => [{ value: null, title: tx('common.allVehicles') }, ...vehicles.value.map((v) => ({ value: v.vehicle_id, title: v.display_name }))])

async function load() {
  loading.value = true; loadError.value = null
  try { devices.value = await vehiclesApi.listDevices({ vehicleId: vehicleId.value ?? undefined, state: state.value }) } catch (e) { loadError.value = adminErrorMessage(e); devices.value = [] } finally { loading.value = false }
}
onMounted(async () => {
  if (store.status?.admin !== 'ok') return
  void load()
  try { vehicles.value = await vehiclesApi.listVehicles() } catch { /* filter falls back to "all" */ }
})
watch([state, vehicleId], () => {
  void router.replace({ query: { ...(state.value !== 'all' ? { state: state.value } : {}), ...(vehicleId.value ? { vehicle: vehicleId.value } : {}) } })
  void load()
})

function openRevoke(d: AdminDevice) { revokeTarget.value = d; revokeOpen.value = true }
function onRevoked(r: RevokeDeviceResult) {
  notice.value = r.newly_revoked ? tx('vehicles.theDeviceWasDisabled') : tx('vehicles.thisDeviceWasAlreadyDisabled')
  void load()
}
</script>

<template>
  <div>
    <SectionTabs />
    <AdminGate>
      <div class="d-flex flex-wrap align-center ga-2 mb-2">
        <v-select v-model="state" :items="STATES" :label="tx('common.status')" density="compact" hide-details variant="outlined" style="max-width: 160px" data-test="device-state-filter" />
        <v-select v-model="vehicleId" :items="vehicleItems" :label="tx('common.vehicle')" density="compact" hide-details variant="outlined" style="max-width: 260px" data-test="device-vehicle-filter" />
        <v-btn variant="text" :prepend-icon="icons.refresh" :loading="loading" @click="load">{{ tx('vehicles.refresh') }}</v-btn>
      </div>
      <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-2" data-test="admin-notice" @click:close="notice = null">{{ notice }}</v-alert>
      <StateBlock :loading="loading && !devices.length" :error="loadError" :empty="!devices.length" :empty-text="tx('vehicles.noMatchingDevices')">
        <DevicesTable :devices="devices" show-vehicle @revoke="openRevoke" @changed="load" />
      </StateBlock>
      <RevokeDeviceDialog v-model="revokeOpen" :device="revokeTarget" @revoked="onRevoked" />
    </AdminGate>
  </div>
</template>
