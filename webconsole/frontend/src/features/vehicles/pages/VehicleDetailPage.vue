<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { vehiclesApi, type AdminDevice, type AdminVehicle, type CodeStatus, type RevokeDeviceResult } from '../api'
import { adminErrorMessage } from '../rules'
import { useAdminMe } from '../useAdminMe'
import { fmtAge, fmtDateTime } from '@/shared/time'
import { loadVehicles, store } from '@/shared/store'
import { isOwner } from '@/shared/auth'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from '../components/AdminGate.vue'
import ErrorAlert from '../components/ErrorAlert.vue'
import VehicleNameDialog from '../components/VehicleNameDialog.vue'
import IssueCodeDialog from '../components/IssueCodeDialog.vue'
import DevicesTable from '../components/DevicesTable.vue'
import CodeHistoryTable from '../components/CodeHistoryTable.vue'
import LoggerDefinitionCard from '../components/LoggerDefinitionCard.vue'
import SharingCard from '../components/SharingCard.vue'
import RemoveVehicleDialog from '../components/RemoveVehicleDialog.vue'
import RevokeDeviceDialog from '../components/RevokeDeviceDialog.vue'

const props = defineProps<{ vehicleId: string }>()

const vehicle = ref<AdminVehicle | null>(null)
const codes = ref<CodeStatus[]>([])
const devices = ref<AdminDevice[]>([])
const loading = ref(false)
const loadError = ref<string | null>(null)
const codesError = ref<string | null>(null)
const devicesError = ref<string | null>(null)
const opError = ref<string | null>(null)
const notice = ref<string | null>(null)
const busyRevokeCodes = ref(false)
const { me, loadMe } = useAdminMe()
const enrollmentEnabled = computed(() => me.value?.features.enrollment === true)

/** Remounts the definition card on every (re)load so that its device states are fresh. */
const definitionKey = ref(0)

const renameOpen = ref(false)
const issueOpen = ref(false)
const revokeOpen = ref(false)
const removeOpen = ref(false)
const router = useRouter()
const revokeTarget = ref<AdminDevice | null>(null)

async function loadCodes() {
  try { codes.value = (await vehiclesApi.listCodes(props.vehicleId, 10)).codes; codesError.value = null } catch (e) { codesError.value = adminErrorMessage(e) }
}
async function loadDevices() {
  try { devices.value = await vehiclesApi.listDevices({ vehicleId: props.vehicleId }); devicesError.value = null } catch (e) { devicesError.value = adminErrorMessage(e) }
}
async function load() {
  loading.value = true; loadError.value = null
  try {
    vehicle.value = await vehiclesApi.getVehicle(props.vehicleId)
    definitionKey.value += 1
    await Promise.all([loadCodes(), loadDevices()])
  } catch (e) { loadError.value = adminErrorMessage(e); vehicle.value = null } finally { loading.value = false }
}
onMounted(() => { if (store.status?.admin === 'ok') { void load(); void loadMe() } })

async function revokePending() {
  if (busyRevokeCodes.value) return
  busyRevokeCodes.value = true; opError.value = null
  try {
    const r = await vehiclesApi.revokePendingCodes(props.vehicleId)
    notice.value = r.revoked_codes ? tx('vehicles.canceledUnusedCodes', { count: r.revoked_codes }) : tx('vehicles.thereWereNoUnusedCodes')
    await load()
  } catch (e) { opError.value = adminErrorMessage(e) } finally { busyRevokeCodes.value = false }
}
function onRenamed(v: AdminVehicle) { vehicle.value = v; notice.value = tx('vehicles.theNameWasChanged'); void loadDevices(); void loadVehicles() }
function openRevoke(d: AdminDevice) { revokeTarget.value = d; revokeOpen.value = true }
async function onRemoved(v: AdminVehicle) {
  await router.push({ path: '/vehicles', query: { removed: v.vehicle_id } })
  await loadVehicles()
}
function onRevoked(r: RevokeDeviceResult) {
  notice.value = r.newly_revoked ? tx('vehicles.theDeviceWasDisabled') : tx('vehicles.thisDeviceWasAlreadyDisabled')
  void load()
}
</script>

<template>
  <div>
    <v-btn variant="text" size="small" :prepend-icon="icons.prev" to="/vehicles" class="mb-2">{{ tx('vehicles.vehicles') }}</v-btn>
    <AdminGate>
      <StateBlock :loading="loading && !vehicle" :error="loadError">
        <template v-if="vehicle">
          <div class="d-flex flex-wrap align-center ga-2 mb-1">
            <h2 class="text-title-large" data-test="vehicle-title">{{ vehicle.display_name }}</h2>
            <v-btn size="small" variant="text" data-test="vehicle-rename" @click="renameOpen = true">{{ tx('vehicles.rename') }}</v-btn>
            <v-btn v-if="isOwner" size="small" variant="text" color="error" data-test="vehicle-remove" @click="removeOpen = true">{{ tx('vehicles.remove') }}</v-btn>
            <v-spacer />
            <v-btn variant="text" :prepend-icon="icons.refresh" :loading="loading" @click="load">{{ tx('vehicles.refresh') }}</v-btn>
          </div>
          <div class="text-caption text-medium-emphasis mb-3">
            {{ tx('vehicles.vehicleId') }} <span class="mono">{{ vehicle.vehicle_id }}</span>{{ tx('vehicles.registeredLastReceived', { time: fmtDateTime(vehicle.created_at, store.displayTz, false) }) }}
            <template v-if="vehicle.last_received_at">{{ tx('common.joinNameId', { name: fmtDateTime(vehicle.last_received_at, store.displayTz, false), id: fmtAge(vehicle.last_received_at) }) }}</template>
            <template v-else>{{ tx('vehicles.never') }}</template>
          </div>
          <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-2" data-test="admin-notice" @click:close="notice = null">{{ notice }}</v-alert>
          <ErrorAlert :message="opError" @close="opError = null" />

          <v-card class="mb-4">
            <v-card-title class="text-title-medium">{{ tx('vehicles.pairingCode') }}</v-card-title>
            <v-card-text>
              <div class="d-flex flex-wrap align-center ga-2 mb-2">
                <v-btn color="primary" variant="flat" :disabled="!enrollmentEnabled" data-test="detail-issue" @click="issueOpen = true">{{ tx('vehicles.issueCode') }}</v-btn>
                <v-btn variant="tonal" color="warning" :disabled="!vehicle.pending_code" :loading="busyRevokeCodes" data-test="detail-revoke-codes" @click="revokePending">{{ tx('vehicles.cancelUnusedCodes') }}</v-btn>
                <span v-if="vehicle.pending_code" class="text-body-2" data-test="detail-pending">{{ tx('vehicles.hasAnActiveCodeExpires', { time: fmtDateTime(vehicle.pending_code.expires_at, store.displayTz) }) }}</span>
              </div>
              <p v-if="me && !enrollmentEnabled" class="text-body-2 text-medium-emphasis mb-2" data-test="enrollment-disabled">{{ tx('vehicles.pairingIsDisabledOnThe') }}</p>
              <StateBlock :error="codesError" :empty="!codes.length" :empty-text="tx('vehicles.noCodesIssuedYet')">
                <CodeHistoryTable :codes="codes" />
              </StateBlock>
            </v-card-text>
          </v-card>

          <SharingCard :vehicle-id="vehicle.vehicle_id" class="mb-4" />

          <LoggerDefinitionCard :key="definitionKey" :vehicle-id="vehicle.vehicle_id" class="mb-4" />

          <v-card>
            <v-card-title class="text-title-medium">{{ tx('common.device') }}</v-card-title>
            <v-card-text>
              <StateBlock :error="devicesError" :empty="!devices.length" :empty-text="tx('vehicles.noDevicesRegisterOneWith')">
                <DevicesTable :devices="devices" @revoke="openRevoke" @changed="loadDevices" />
              </StateBlock>
            </v-card-text>
          </v-card>

          <VehicleNameDialog v-model="renameOpen" :vehicle="vehicle" @saved="onRenamed" />
          <IssueCodeDialog v-model="issueOpen" :vehicle-id="vehicle.vehicle_id" :vehicle-name="vehicle.display_name"
                           :has-pending="!!vehicle.pending_code" @issued="load" />
          <RemoveVehicleDialog v-model="removeOpen" :vehicle="vehicle" @removed="onRemoved" />
          <RevokeDeviceDialog v-model="revokeOpen" :device="revokeTarget" @revoked="onRevoked" />
        </template>
      </StateBlock>
    </AdminGate>
  </div>
</template>
