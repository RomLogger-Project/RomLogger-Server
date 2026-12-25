<script setup lang="ts">
// Choose items and rates (?base=<id> starts from an existing plan). The main button asks the
// Server to validate and queue the change at once (M3.1); a draft can be saved instead.
import { tx } from '@/shared/i18n'
import { deviceItems } from '@/shared/deviceName'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from './components/AdminGate.vue'
import { errorText, isUuid, plansApi } from './api'
import { availabilityLabel, buildDraft, checkDraft, DRAFT_EXPIRY_OPTIONS, parseRate, problemText, PURPOSE_MAX, refusalText, type Selection } from './model'
import type { ApplyResponse, PlannableParameter, PlanLimits, SensorKind } from './types'

const route = useRoute()
const router = useRouter()
const adminOk = computed(() => store.status?.admin === 'ok')
const baseId = computed(() => (isUuid(route.query.base) ? route.query.base : null))

const vehicleId = ref<string | null>(store.vehicleId)
const purpose = ref('')
const expires = ref(3600)
const catalog = ref<PlannableParameter[]>([])
const limits = ref<PlanLimits | null>(null)
const snapshotId = ref<string | null>(null)
/** parameter_id -> rate text ('' = server default); presence = selected */
const picked = reactive(new Map<string, string>())
const kind = ref<SensorKind | 'all'>('all')
const search = ref('')
const loading = ref(false)
const error = ref<string | null>(null)
const saving = ref(false)
const saveError = ref<string | null>(null)
const baseLoaded = ref(false)

async function loadBase() {
  if (!baseId.value || !adminOk.value) return
  try {
    const b = await plansApi.detail(baseId.value)
    vehicleId.value = b.vehicle_id
    purpose.value = b.purpose
    picked.clear()
    for (const p of b.parameters) picked.set(p.parameter_id, p.rate_hz === null ? '' : String(p.rate_hz))
    baseLoaded.value = true
  } catch (e) { error.value = tx('plans.cannotLoadTheOriginalPlan', { message: errorText(e) }) }
}
async function loadCatalog() {
  catalog.value = []; limits.value = null
  if (!vehicleId.value || !adminOk.value) return
  loading.value = true; error.value = null
  try {
    const r = await plansApi.plannable(vehicleId.value)
    catalog.value = r.parameters; limits.value = r.limits; snapshotId.value = r.capability_snapshot_id
  } catch (e) { error.value = errorText(e) } finally { loading.value = false }
}
watch(adminOk, async (ok) => { if (ok) { await loadBase(); await loadCatalog() } }, { immediate: true })
watch(vehicleId, (v, old) => { if (old !== undefined && v !== old) { if (!baseId.value) picked.clear(); loadCatalog() } })

const shown = computed(() => {
  const q = search.value.trim().toLowerCase()
  return catalog.value.filter((p) => (kind.value === 'all' || p.sensor_kind === kind.value)
    && (!q || p.parameter_id.toLowerCase().includes(q) || (p.name ?? '').toLowerCase().includes(q)))
})
const selection = computed<Selection[]>(() => [...picked].map(([id, t]) => ({ parameter_id: id, rate_hz: parseRate(t) })))
const check = computed(() => checkDraft(purpose.value, selection.value, catalog.value, limits.value))
const unknownPicked = computed(() => [...picked.keys()].filter((id) => !catalog.value.some((c) => c.parameter_id === id)))

function toggle(p: PlannableParameter, on: boolean | null) {
  if (on) picked.set(p.parameter_id, picked.get(p.parameter_id) ?? '')
  else picked.delete(p.parameter_id)
}

async function save() {
  if (!vehicleId.value || !check.value.ok) return
  saving.value = true; saveError.value = null
  try {
    const r = await plansApi.createDraft(buildDraft(vehicleId.value, purpose.value, selection.value, expires.value, baseId.value))
    router.push(`/plans/${r.plan_revision_id}`)
  } catch (e) { saveError.value = tx('plans.couldNotSave', { message: errorText(e) }) } finally { saving.value = false }
}
const applying = ref(false)
const refusal = ref<Extract<ApplyResponse, { accepted: false }> | null>(null)
const deviceIds = ref<string[]>([])
const deviceId = ref<string | null>(null)
watch(vehicleId, () => { refusal.value = null; deviceIds.value = []; deviceId.value = null })

async function apply() {
  if (!vehicleId.value || !check.value.ok) return
  applying.value = true; saveError.value = null; refusal.value = null
  try {
    const { vehicle_id, purpose: text, parameters } = buildDraft(vehicleId.value, purpose.value, selection.value, 0, null)
    const r = await plansApi.apply({ vehicle_id, purpose: text, parameters, device_id: deviceId.value })
    if (r.accepted) router.push(`/plans/${r.plan_revision_id}`)
    else { refusal.value = r; if (r.device_ids) deviceIds.value = r.device_ids }
  } catch (e) { saveError.value = tx('plans.couldNotRegisterTheChange', { message: errorText(e) }) } finally { applying.value = false }
}
const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <v-btn :prepend-icon="icons.prev" variant="text" size="small" to="/plans">{{ tx('plans.list') }}</v-btn>
    </div>
    <AdminGate>
      <v-alert type="info" variant="tonal" density="compact" class="mb-3 text-body-2">
        {{ tx('plans.theCurrentParametersWillBe') }}<b>{{ tx('plans.completelyReplaced') }}</b>{{ tx('plans.byYourSelection') }}
      </v-alert>
      <v-row density="compact">
        <v-col cols="12" md="4">
          <v-select v-model="vehicleId" :items="vehicleItems" :label="tx('common.vehicle')" density="compact" :disabled="!!baseId" data-test="draft-vehicle" />
        </v-col>
        <v-col cols="12" md="5">
          <v-text-field v-model="purpose" :label="tx('plans.purposeRequired')" density="compact" :counter="PURPOSE_MAX" :maxlength="PURPOSE_MAX" data-test="draft-purpose" />
        </v-col>
        <v-col cols="12" md="3">
          <v-select v-model="expires" :items="DRAFT_EXPIRY_OPTIONS" item-title="text" item-value="value" :label="tx('plans.draftExpires')" density="compact" data-test="draft-expires" />
        </v-col>
      </v-row>

      <StateBlock :loading="loading" :error="error" :empty="!!vehicleId && !catalog.length" :empty-text="tx('plans.thisVehicleHasNoParameters')">
        <div v-if="!vehicleId" class="text-medium-emphasis">{{ tx('plans.selectAVehicle') }}</div>
        <template v-else>
          <div class="d-flex flex-wrap ga-2 align-center mb-1">
            <v-btn-toggle v-model="kind" mandatory density="compact" variant="outlined" data-test="draft-kind">
              <v-btn value="all" size="small">{{ tx('common.all') }}</v-btn><v-btn value="ecu" size="small">ECU</v-btn>
              <v-btn value="gnss" size="small">GNSS</v-btn><v-btn value="imu" size="small">IMU</v-btn>
            </v-btn-toggle>
            <v-text-field v-model="search" :prepend-inner-icon="icons.search" :placeholder="tx('plans.filterByIdOrName')" density="compact" hide-details style="max-width: 260px" />
            <v-spacer />
            <span class="text-body-2" data-test="draft-count">{{ tx('plans.selected', { count: picked.size }) }}<span v-if="limits">{{ tx('plans.upToForEcuIn', { ecuMax: limits.per_sensor.ecu.max_parameters, max: limits.max_total_parameters }) }}</span></span>
          </div>
          <div class="text-caption text-medium-emphasis mb-2">
            {{ tx('plans.allEcuParametersShareOne') }}
          </div>
          <v-table density="compact" data-test="draft-catalog">
            <thead><tr><th></th><th>ID</th><th>{{ tx('common.name2') }}</th><th>{{ tx('common.unit') }}</th><th>{{ tx('common.type') }}</th><th>{{ tx('plans.readable') }}</th><th>{{ tx('plans.rateHz') }}</th></tr></thead>
            <tbody>
              <tr v-for="p in shown" :key="p.parameter_id" :data-test="`draft-row-${p.parameter_id}`">
                <td><v-checkbox-btn :model-value="picked.has(p.parameter_id)" :disabled="p.availability === 'unsupported'" density="compact"
                                    :data-test="`draft-pick-${p.parameter_id}`" @update:model-value="(v: boolean | null) => toggle(p, v)" /></td>
                <td class="mono">{{ p.parameter_id }}</td>
                <td>{{ p.name ?? '—' }}</td>
                <td>{{ p.unit ?? '—' }}</td>
                <td>{{ p.sensor_kind.toUpperCase() }}</td>
                <td><v-chip size="x-small" label variant="tonal" :color="availabilityLabel(p.availability, p.verified).tone">{{ availabilityLabel(p.availability, p.verified).text }}</v-chip></td>
                <td style="width: 140px">
                  <v-text-field v-if="picked.has(p.parameter_id)" :model-value="picked.get(p.parameter_id)" density="compact" hide-details
                                type="number" min="0" :max="p.max_rate_hz" step="0.5" :placeholder="tx('plans.joinKindHz', { kind: p.sensor_kind === 'ecu' ? tx('common.max') : tx('plans.default'), hz: p.max_rate_hz })"
                                :data-test="`draft-rate-${p.parameter_id}`" @update:model-value="(v: string) => picked.set(p.parameter_id, v)" />
                </td>
              </tr>
            </tbody>
          </v-table>
          <v-alert v-if="unknownPicked.length" type="error" variant="tonal" density="compact" class="mt-2">
            {{ tx('plans.notAvailableNow', { names: unknownPicked.join(', ') }) }}
            <v-btn size="x-small" variant="text" @click="unknownPicked.forEach((id) => picked.delete(id))">{{ tx('plans.remove') }}</v-btn>
          </v-alert>
        </template>
      </StateBlock>

      <div class="mt-3" data-test="draft-check">
        <v-alert v-if="check.errors.length" type="error" variant="tonal" density="compact" class="mb-2">
          <ul class="pl-4"><li v-for="e in check.errors" :key="e">{{ e }}</li></ul>
        </v-alert>
        <v-alert v-if="check.warnings.length" type="warning" variant="tonal" density="compact" class="mb-2">
          <ul class="pl-4"><li v-for="w in check.warnings" :key="w">{{ w }}</li></ul>
        </v-alert>
        <v-alert v-if="saveError" type="error" variant="tonal" density="compact" class="mb-2" data-test="draft-save-error">{{ saveError }}</v-alert>
        <v-alert v-if="refusal" type="warning" variant="tonal" density="compact" class="mb-2" data-test="apply-refused">
          {{ refusalText(refusal) }}
          <ul v-if="refusal.problems?.length" class="pl-4"><li v-for="(p, i) in refusal.problems" :key="i">{{ problemText(p) }}</li></ul>
        </v-alert>
        <v-select v-if="deviceIds.length" v-model="deviceId" :items="deviceItems(deviceIds)" :label="tx('common.device')" density="compact" hide-details class="mb-2" style="max-width: 420px" data-test="apply-device" />
        <div class="d-flex flex-wrap ga-2">
          <v-btn color="primary" variant="flat" :disabled="!check.ok || saving || applying || !vehicleId" :loading="applying" data-test="apply-submit" @click="apply">{{ tx('plans.changeMeasurementToThis') }}</v-btn>
          <v-btn variant="text" :disabled="!check.ok || saving || applying || !vehicleId" :loading="saving" data-test="draft-save" @click="save">{{ tx('plans.saveAsDraft') }}</v-btn>
        </div>
      </div>
    </AdminGate>
  </div>
</template>
