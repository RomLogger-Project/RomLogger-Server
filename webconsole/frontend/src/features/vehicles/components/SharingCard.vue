<script setup lang="ts">
// Who may use this vehicle besides the owners.
import { tx } from '@/shared/i18n'
import { onMounted, ref } from 'vue'
import { api, type Share } from '@/shared/api'
import { isOwner } from '@/shared/auth'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'
import StateBlock from '@/shared/components/StateBlock.vue'
import { vehiclesApi } from '../api'
import { adminErrorMessage } from '../rules'
import { canEditShare, SHARE_ROLE } from '../sharing'
import ErrorAlert from './ErrorAlert.vue'
import ShareDialog from './ShareDialog.vue'

const props = defineProps<{ vehicleId: string }>()
const shares = ref<Share[]>([])
const loaded = ref(false)
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)
const busy = ref(false)
const open = ref(false)
const target = ref<Share | null>(null)
const removing = ref<Share | null>(null)
const name = (s: Share) => s.username ?? tx('vehicles.shareUnknownUser')

async function load() {
  try { shares.value = (await api.shares(props.vehicleId)).items; loadError.value = null } catch (e) { loadError.value = (e as Error).message } finally { loaded.value = true }
}
onMounted(load)
function edit(s: Share | null) { target.value = s; open.value = true }
async function remove() {
  if (!removing.value || busy.value) return
  busy.value = true; error.value = null
  try { await vehiclesApi.unshare(props.vehicleId, removing.value.user_id); await load() } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false; removing.value = null }
}
</script>

<template>
  <v-card data-test="sharing">
    <v-card-title class="text-title-medium d-flex align-center">{{ tx('vehicles.sharing') }}<v-spacer />
      <v-btn size="small" color="primary" variant="flat" data-test="share-add" @click="edit(null)">{{ tx('vehicles.shareAdd') }}</v-btn></v-card-title>
    <v-card-text>
      <ErrorAlert :message="error" @close="error = null" />
      <StateBlock :loading="!loaded" :error="loadError" :empty="!shares.length" :empty-text="tx('vehicles.shareNobody')">
        <v-table density="comfortable">
          <thead class="text-no-wrap"><tr><th>{{ tx('common.username') }}</th><th>{{ tx('vehicles.shareCan') }}</th><th>{{ tx('vehicles.sharePosition') }}</th><th>{{ tx('vehicles.shareAi') }}</th><th>{{ tx('vehicles.shareUntil') }}</th><th /></tr></thead>
          <tbody>
            <tr v-for="s in shares" :key="s.user_id" :data-test="'share-row-' + (s.username ?? s.user_id)">
              <td>{{ name(s) }}<v-chip v-if="s.disabled" size="x-small" label class="ml-1">{{ tx('common.disabled') }}</v-chip></td>
              <td>{{ SHARE_ROLE[s.role] }}</td>
              <td>{{ s.show_position ? tx('vehicles.shareShown') : tx('vehicles.shareHidden') }}</td>
              <td>{{ s.allow_ai ? tx('vehicles.allowed') : tx('vehicles.notAllowed') }}</td>
              <td class="text-no-wrap">{{ s.expires_at ? fmtDateTime(s.expires_at, store.displayTz, false) : tx('vehicles.shareNoEnd') }}
                <v-chip v-if="s.expired" size="x-small" label color="warning" class="ml-1">{{ tx('common.expired') }}</v-chip></td>
              <td class="text-right text-no-wrap">
                <template v-if="canEditShare(s.role, isOwner)">
                  <v-btn size="small" variant="text" color="primary" :data-test="'share-edit-' + (s.username ?? s.user_id)" @click="edit(s)">{{ tx('common.change') }}</v-btn>
                  <v-btn size="small" variant="text" color="error" :data-test="'share-remove-' + (s.username ?? s.user_id)" @click="removing = s">{{ tx('vehicles.shareStop') }}</v-btn>
                </template>
              </td>
            </tr>
          </tbody>
        </v-table>
      </StateBlock>
      <p class="text-caption text-medium-emphasis mt-2 mb-0">{{ tx('vehicles.shareOwners') }}</p>
    </v-card-text>
    <ShareDialog v-model="open" :vehicle-id="vehicleId" :share="target" @saved="load" />
    <v-dialog :model-value="!!removing" max-width="480" :persistent="busy" @update:model-value="removing = null">
      <v-card v-if="removing" :title="tx('vehicles.shareStopTitle', { name: name(removing) })" data-test="share-stop-dialog">
        <v-card-text class="text-body-2">{{ tx('vehicles.shareStopText') }}
          <p v-if="removing.active_devices" class="text-warning mt-2 mb-0" data-test="share-devices">{{ tx('vehicles.shareDevicesStay', { count: removing.active_devices }) }}</p></v-card-text>
        <v-card-actions><v-spacer />
          <v-btn variant="text" :disabled="busy" @click="removing = null">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="error" variant="flat" :loading="busy" data-test="share-stop" @click="remove">{{ tx('vehicles.shareStop') }}</v-btn></v-card-actions>
      </v-card>
    </v-dialog>
  </v-card>
</template>
