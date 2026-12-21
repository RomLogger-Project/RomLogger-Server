<script setup lang="ts">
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
const STATES = [{ value: 'all', title: 'すべて' }, { value: 'active', title: '有効' }, { value: 'revoked', title: '失効済み' }]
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
const vehicleItems = computed(() => [{ value: null, title: 'すべての車両' }, ...vehicles.value.map((v) => ({ value: v.vehicle_id, title: v.display_name }))])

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
  notice.value = r.newly_revoked ? '端末を失効しました。以後この端末からの送信は拒否されます。' : 'この端末はすでに失効済みでした。'
  void load()
}
</script>

<template>
  <div>
    <SectionTabs />
    <AdminGate>
      <div class="d-flex flex-wrap align-center ga-2 mb-2">
        <v-select v-model="state" :items="STATES" label="状態" density="compact" hide-details variant="outlined" style="max-width: 160px" data-test="device-state-filter" />
        <v-select v-model="vehicleId" :items="vehicleItems" label="車両" density="compact" hide-details variant="outlined" style="max-width: 260px" data-test="device-vehicle-filter" />
        <v-btn variant="text" :prepend-icon="icons.refresh" :loading="loading" @click="load">更新</v-btn>
      </div>
      <p class="text-caption text-medium-emphasis mb-2">
        端末はペアリングコードの交換でだけ登録されます。端末トークンはここには表示されず、手動で発行することもできません。
      </p>
      <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-2" data-test="admin-notice" @click:close="notice = null">{{ notice }}</v-alert>
      <StateBlock :loading="loading && !devices.length" :error="loadError" :empty="!devices.length" empty-text="該当する端末はありません">
        <DevicesTable :devices="devices" show-vehicle @revoke="openRevoke" />
      </StateBlock>
      <RevokeDeviceDialog v-model="revokeOpen" :device="revokeTarget" @revoked="onRevoked" />
    </AdminGate>
  </div>
</template>
