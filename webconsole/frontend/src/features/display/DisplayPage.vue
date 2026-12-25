<script setup lang="ts">
// Request what the phone in the car shows, and follow the result. Small on purpose: free
// layout editing is out of scope (#94).
import { tx } from '@/shared/i18n'
import { deviceItems } from '@/shared/deviceName'
import { computed, reactive, ref, watch } from 'vue'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'
import { icons } from '@/shared/icons'
import { adminGet, adminPost } from '@/shared/adminClient'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from '@/features/plans/components/AdminGate.vue'
import { errorText, plansApi } from '@/features/plans/api'
import { actorText } from '@/features/plans/model'
import type { PlanListItem } from '@/features/plans/types'
import {
  buildBody, CUSTOM, EXPIRY_OPTIONS, outcomeLabel, reasonText, refusalText,
  type DisplayForm, type DisplayOptions, type DisplayRequestView, type DisplayResponse,
} from './model'

const adminOk = computed(() => store.status?.admin === 'ok')
const vehicleId = ref<string | null>(store.vehicleId)
const options = ref<DisplayOptions | null>(null)
const requests = ref<DisplayRequestView[]>([])
const plans = ref<PlanListItem[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)
const notice = ref<{ type: 'success' | 'warning' | 'error'; text: string } | null>(null)
const deviceIds = ref<string[]>([])
const form = reactive<DisplayForm>({ choice: 'standard', items: [], name: '', after: null, device: null, expires: null })

async function reload() {
  const v = vehicleId.value
  if (!v || !adminOk.value) return
  try {
    const r = await adminGet<{ requests: DisplayRequestView[] }>(`display/requests?vehicle_id=${v}`)
    if (v === vehicleId.value) { requests.value = r.requests; error.value = null }
  } catch (e) { if (v === vehicleId.value) error.value = errorText(e) }
}
async function load() {
  const v = vehicleId.value
  options.value = null; requests.value = []; plans.value = []; deviceIds.value = []; notice.value = null
  Object.assign(form, { items: [], after: null, device: null })
  if (!v || !adminOk.value) return
  loading.value = true; error.value = null
  try {
    const [o, p] = await Promise.all([
      adminGet<DisplayOptions>(`display/options?vehicle_id=${v}`),
      plansApi.list({ vehicleId: v, state: 'approved', limit: 10 }), reload(),
    ])
    if (v === vehicleId.value) { options.value = o; plans.value = p.plans }
  } catch (e) { if (v === vehicleId.value) error.value = errorText(e) } finally { if (v === vehicleId.value) loading.value = false }
}
watch([adminOk, vehicleId], load, { immediate: true })

const body = computed(() => buildBody(vehicleId.value, form))
async function act(fn: () => Promise<void>) {
  busy.value = true; notice.value = null
  try { await fn() } catch (e) { notice.value = { type: 'error', text: errorText(e) } } finally { busy.value = false }
  await reload()
}
const submit = () => act(async () => {
  const r = await adminPost<DisplayResponse>('display/requests', body.value)
  if (r.accepted) {
    notice.value = { type: 'success', text: r.state === 'already_requested' ? tx('display.theSameChangeIsAlready') : tx('display.registeredTheDisplayChangesWhen') }
  } else {
    if (r.device_ids) deviceIds.value = r.device_ids
    notice.value = { type: 'warning', text: refusalText(r) }
  }
})
const cancel = (id: string) => act(async () => { await adminPost(`display/requests/${id}/cancel`, { vehicle_id: vehicleId.value }) })

const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
const choices = computed(() => [...(options.value?.presets ?? []).map((p) => ({ title: p.name, value: p.preset_id })), { title: tx('display.selectParameters'), value: CUSTOM }])
const chosen = computed(() => options.value?.presets.find((p) => p.preset_id === form.choice)?.parameter_ids.join(tx('common.separator')))
const items = computed(() => (options.value?.items ?? []).filter((i) => !i.range_required && i.availability !== 'unsupported')
  .map((i) => ({ title: tx('common.joinNameId', { name: i.name, id: i.parameter_id }), value: i.parameter_id })))
const planItems = computed(() => [{ title: tx('display.noneChangeTheDisplayOnly'), value: null as string | null }, ...plans.value.map((p) => ({ title: p.purpose, value: p.plan_revision_id as string | null }))])
const fmt = (t: string) => fmtDateTime(t, store.displayTz, false)
</script>

<template>
  <div>
    <AdminGate>
      <v-alert type="info" variant="tonal" density="compact" class="mb-3 text-body-2">
        {{ tx('display.changesTheParametersShownOn') }}
      </v-alert>
      <v-select v-model="vehicleId" :items="vehicleItems" :label="tx('common.vehicle')" density="compact" style="max-width: 420px" data-test="display-vehicle" />
      <StateBlock :loading="loading" :error="error" :empty="!vehicleId" :empty-text="tx('display.selectAVehicle')">
        <v-row density="compact">
          <v-col cols="12" md="3"><v-select v-model="form.choice" :items="choices" :label="tx('common.display')" density="compact" data-test="display-choice" /></v-col>
          <template v-if="form.choice === CUSTOM">
            <v-col cols="12" md="3"><v-text-field v-model="form.name" :label="tx('common.name')" density="compact" :maxlength="options?.limits.max_name" data-test="display-name" /></v-col>
            <v-col cols="12" md="6"><v-autocomplete v-model="form.items" :items="items" :label="tx('display.parametersToShowInSelected')" multiple chips closable-chips density="compact"
              :hint="tx('common.upToParameters', { max: options?.limits.max_widgets })" persistent-hint data-test="display-items" /></v-col>
          </template>
          <v-col v-else cols="12" md="9" class="text-caption text-medium-emphasis align-self-center">{{ chosen }}</v-col>
          <v-col cols="12" md="6"><v-select v-model="form.after" :items="planItems" :label="tx('display.applyWithAMeasurementChange')" density="compact" data-test="display-after" /></v-col>
          <v-col cols="12" md="3"><v-select v-model="form.expires" :items="EXPIRY_OPTIONS" :label="tx('display.applyBefore')" density="compact" /></v-col>
          <v-col v-if="deviceIds.length" cols="12" md="6"><v-select v-model="form.device" :items="deviceItems(deviceIds)" :label="tx('common.device')" density="compact" data-test="display-device" /></v-col>
        </v-row>
        <v-alert v-if="notice" :type="notice.type" variant="tonal" density="compact" class="mb-2" data-test="display-notice">{{ notice.text }}</v-alert>
        <v-btn color="primary" variant="flat" :disabled="!body || busy" :loading="busy" data-test="display-submit" @click="submit">{{ tx('display.changeDisplay') }}</v-btn>

        <div class="d-flex align-center mt-5 mb-1">
          <div class="text-subtitle-1">{{ tx('display.changeHistory') }}</div>
          <v-btn :icon="icons.refresh" variant="text" size="small" :title="tx('common.reload')" data-test="display-reload" @click="reload" />
        </div>
        <v-table v-if="requests.length" density="compact" data-test="display-table">
          <thead><tr><th>{{ tx('display.result') }}</th><th>{{ tx('common.display') }}</th><th>{{ tx('common.registered') }}</th><th>{{ tx('common.expires') }}</th><th></th></tr></thead>
          <tbody>
            <tr v-for="r in requests" :key="r.display_request_id" data-test="display-row" :data-outcome="r.outcome">
              <td>
                <v-chip size="small" label variant="tonal" :color="outcomeLabel(r.outcome).tone">{{ outcomeLabel(r.outcome).text }}</v-chip>
                <div class="text-caption">{{ reasonText(r) }}</div>
              </td>
              <td>{{ r.preset.name }}<div class="text-caption text-medium-emphasis">{{ r.preset.widgets.map((w) => w.label).join(tx('common.separator')) }}<span v-if="r.after_plan_revision_id">{{ tx('display.with') }}<router-link :to="`/plans/${r.after_plan_revision_id}`">{{ tx('display.measurementChange') }}</router-link>{{ tx('display.separator') }}</span></div></td>
              <td>{{ fmt(r.issued_at) }}<div class="text-caption text-medium-emphasis">{{ actorText(r.requested_by) }}</div></td>
              <td>{{ fmt(r.expires_at) }}</td>
              <td><v-btn v-if="r.can_cancel" size="small" variant="text" :disabled="busy" data-test="display-cancel" @click="cancel(r.display_request_id)">{{ tx('display.withdraw') }}</v-btn></td>
            </tr>
          </tbody>
        </v-table>
        <div v-else class="text-medium-emphasis">{{ tx('display.noChangesYet') }}</div>
      </StateBlock>
    </AdminGate>
  </div>
</template>
