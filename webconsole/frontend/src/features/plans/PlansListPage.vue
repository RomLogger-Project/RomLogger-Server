<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from './components/AdminGate.vue'
import PlanStateChip from './components/PlanStateChip.vue'
import { errorText, isUuid, plansApi } from './api'
import { actorText, FILTERS } from './model'
import type { PlanListItem, PlanStateFilter } from './types'

const route = useRoute()
const router = useRouter()
const STATES = new Set(FILTERS.map((f) => f.value).filter(Boolean))

const state = ref<PlanStateFilter | null>(
  STATES.has(route.query.state as PlanStateFilter) ? route.query.state as PlanStateFilter : null)
const vehicleId = ref<string | null>(isUuid(route.query.vehicle) ? route.query.vehicle : null)
const plans = ref<PlanListItem[]>([])
const truncated = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)
const adminOk = computed(() => store.status?.admin === 'ok')

async function load() {
  if (!adminOk.value) return
  loading.value = true; error.value = null
  try {
    const r = await plansApi.list({ vehicleId: vehicleId.value, state: state.value, limit: 100 })
    plans.value = r.plans; truncated.value = r.truncated
  } catch (e) {
    plans.value = []; error.value = errorText(e)
  } finally { loading.value = false }
}

watch([state, vehicleId], () => {
  router.replace({ query: { ...(state.value ? { state: state.value } : {}), ...(vehicleId.value ? { vehicle: vehicleId.value } : {}) } })
  load()
})
watch(adminOk, (ok) => { if (ok) load() }, { immediate: true })

const vehicleItems = computed(() => [{ title: tx('common.allVehicles'), value: null as string | null }, ...store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id as string | null }))])
const fmt = (t: string | null) => fmtDateTime(t, store.displayTz, false)
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <v-spacer />
      <v-btn v-if="adminOk" color="primary" variant="tonal" to="/plans/new" data-test="plans-new">{{ tx('plans.changeMeasurement') }}</v-btn>
    </div>
    <AdminGate>
      <div class="d-flex flex-wrap ga-2 align-center mb-2">
        <v-chip-group v-model="state" mandatory selected-class="text-primary" data-test="plans-filter">
          <v-chip v-for="f in FILTERS" :key="String(f.value)" :value="f.value" size="small" label variant="outlined" :data-test="`plans-filter-${f.value ?? 'all'}`">{{ f.text }}</v-chip>
        </v-chip-group>
        <v-spacer />
        <v-select v-model="vehicleId" :items="vehicleItems" density="compact" hide-details style="max-width: 260px" :prepend-inner-icon="icons.vehicle" data-test="plans-vehicle" />
        <v-btn :icon="icons.refresh" variant="text" size="small" :title="tx('common.reload')" data-test="plans-reload" @click="load" />
      </div>
      <StateBlock :loading="loading" :error="error" :empty="!plans.length" :empty-text="tx('plans.noMeasurementPlans')">
        <v-alert v-if="truncated" type="warning" variant="tonal" density="compact" class="mb-2" data-test="plans-truncated">
          {{ tx('plans.oldPlansAreNotShown') }}
        </v-alert>
        <v-table density="compact" data-test="plans-table">
          <thead>
            <tr><th>{{ tx('common.status') }}</th><th>{{ tx('plans.purpose') }}</th><th>{{ tx('common.vehicle') }}</th><th class="text-end">{{ tx('common.parameters') }}</th><th>{{ tx('plans.check') }}</th><th>{{ tx('plans.created') }}</th><th>{{ tx('common.expires') }}</th></tr>
          </thead>
          <tbody>
            <tr v-for="p in plans" :key="p.plan_revision_id" class="row" data-test="plans-row" :data-id="p.plan_revision_id" @click="router.push(`/plans/${p.plan_revision_id}`)">
              <td><PlanStateChip :state="p.state" /></td>
              <td class="purpose">
                <router-link :to="`/plans/${p.plan_revision_id}`" @click.stop>{{ p.purpose }}</router-link>
                <div class="text-caption text-medium-emphasis">{{ tx('plans.version2', { number: p.revision_number }) }}</div>
              </td>
              <td>{{ p.vehicle_display_name }}</td>
              <td class="text-end">{{ p.parameter_count }}</td>
              <td>
                <v-chip size="x-small" label variant="tonal" :color="p.validation_ok ? 'success' : 'error'">{{ p.validation_ok ? 'OK' : tx('plans.hasUnusableParameters') }}</v-chip>
              </td>
              <td><div>{{ fmt(p.created_at) }}</div><div class="text-caption text-medium-emphasis">{{ actorText(p.created_by) }}</div></td>
              <td class="text-caption">
                <template v-if="p.state === 'draft'">{{ tx('plans.draft', { time: fmt(p.draft_expires_at) }) }}</template>
                <template v-else-if="p.approval_expires_at">{{ tx('plans.send', { time: fmt(p.approval_expires_at) }) }}</template>
                <template v-else>—</template>
              </td>
            </tr>
          </tbody>
        </v-table>
      </StateBlock>
    </AdminGate>
  </div>
</template>

<style scoped>
.row { cursor: pointer; }
.purpose { min-width: 160px; max-width: 360px; word-break: break-word; }
</style>
