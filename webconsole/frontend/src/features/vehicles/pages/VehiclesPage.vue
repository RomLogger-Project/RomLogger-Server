<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref } from 'vue'
import { vehiclesApi, type AdminVehicle } from '../api'
import { adminErrorMessage } from '../rules'
import { useAdminMe } from '../useAdminMe'
import { fmtAge, fmtDateTime } from '@/shared/time'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from '../components/AdminGate.vue'
import SectionTabs from '../components/SectionTabs.vue'
import ErrorAlert from '../components/ErrorAlert.vue'
import VehicleNameDialog from '../components/VehicleNameDialog.vue'
import IssueCodeDialog from '../components/IssueCodeDialog.vue'

const vehicles = ref<AdminVehicle[]>([])
const loading = ref(false)
const loadError = ref<string | null>(null)
const notice = ref<string | null>(null)
const opError = ref<string | null>(null)
const { me, meError, loadMe } = useAdminMe()
const enrollmentEnabled = computed(() => me.value?.features.enrollment === true)

const createOpen = ref(false)
const issueOpen = ref(false)
const issueTarget = ref<AdminVehicle | null>(null)

async function load() {
  loading.value = true; loadError.value = null
  try { vehicles.value = await vehiclesApi.listVehicles() } catch (e) { loadError.value = adminErrorMessage(e) } finally { loading.value = false }
}
onMounted(() => { if (store.status?.admin === 'ok') { void load(); void loadMe() } })

function onCreated(v: AdminVehicle) {
  notice.value = tx('vehicles.registeredYouCanNowIssue', { name: v.display_name })
  void load()
}
function openIssue(v: AdminVehicle) { issueTarget.value = v; issueOpen.value = true }
</script>

<template>
  <div>
    <SectionTabs />
    <AdminGate>
      <div class="d-flex flex-wrap align-center ga-2 mb-2">
        <v-btn color="primary" variant="flat" data-test="vehicle-create" @click="createOpen = true">{{ tx('vehicles.registerAVehicle') }}</v-btn>
        <v-btn variant="text" :prepend-icon="icons.refresh" :loading="loading" data-test="vehicles-refresh" @click="load">{{ tx('vehicles.refresh') }}</v-btn>
        <v-spacer />
        <span v-if="me" class="text-caption text-medium-emphasis" data-test="admin-subject">{{ tx('vehicles.administrator', { name: me.subject_hint }) }}</span>
      </div>
      <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-2" data-test="admin-notice" @click:close="notice = null">{{ notice }}</v-alert>
      <v-alert v-if="me && !enrollmentEnabled" type="info" variant="tonal" density="compact" class="mb-2" data-test="enrollment-disabled">
        {{ tx('vehicles.pairingIsDisabledOnThe') }}
      </v-alert>
      <ErrorAlert v-if="meError" :message="adminErrorMessage(meError)" />
      <ErrorAlert :message="opError" @close="opError = null" />

      <StateBlock :loading="loading && !vehicles.length" :error="loadError" :empty="!vehicles.length" :empty-text="tx('vehicles.noVehiclesAddOneWith')">
        <v-table density="comfortable" data-test="vehicles-table">
          <thead class="text-no-wrap">
            <tr><th>{{ tx('common.displayName') }}</th><th>{{ tx('vehicles.devicesActiveDisabled') }}</th><th>{{ tx('common.lastReceived') }}</th><th>{{ tx('vehicles.unusedCode') }}</th><th>{{ tx('common.registered') }}</th><th /></tr>
          </thead>
          <tbody>
            <tr v-for="v in vehicles" :key="v.vehicle_id" :data-test="'vehicle-row-' + v.vehicle_id">
              <td><router-link :to="'/vehicles/' + v.vehicle_id" data-test="vehicle-link">{{ v.display_name }}</router-link></td>
              <td>{{ v.devices.active }} / {{ v.devices.revoked }}</td>
              <td class="text-no-wrap">
                <template v-if="v.last_received_at">{{ fmtDateTime(v.last_received_at, store.displayTz, false) }}<div class="text-caption text-medium-emphasis">{{ fmtAge(v.last_received_at) }}</div></template>
                <span v-else class="text-medium-emphasis">{{ tx('vehicles.never') }}</span>
              </td>
              <td class="text-no-wrap">
                <template v-if="v.pending_code">{{ tx('vehicles.expires3', { time: fmtDateTime(v.pending_code.expires_at, store.displayTz) }) }}</template>
                <span v-else class="text-medium-emphasis">{{ tx('common.no') }}</span>
              </td>
              <td class="text-no-wrap">{{ fmtDateTime(v.created_at, store.displayTz, false) }}</td>
              <td class="text-right text-no-wrap">
                <v-btn size="small" variant="tonal" :disabled="!enrollmentEnabled" :data-test="'vehicle-issue-' + v.vehicle_id" @click="openIssue(v)">{{ tx('vehicles.issueCode2') }}</v-btn>
                <v-btn size="small" variant="text" :to="'/vehicles/' + v.vehicle_id">{{ tx('common.details') }}</v-btn>
              </td>
            </tr>
          </tbody>
        </v-table>
      </StateBlock>

      <VehicleNameDialog v-model="createOpen" @saved="onCreated" />
      <IssueCodeDialog v-if="issueTarget" v-model="issueOpen" :vehicle-id="issueTarget.vehicle_id" :vehicle-name="issueTarget.display_name"
                       :has-pending="!!issueTarget.pending_code" @issued="load" />
    </AdminGate>
  </div>
</template>
