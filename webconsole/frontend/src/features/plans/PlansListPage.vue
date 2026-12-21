<script setup lang="ts">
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
  route.query.state === 'all' ? null : STATES.has(route.query.state as PlanStateFilter) ? route.query.state as PlanStateFilter : 'pending')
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
  router.replace({ query: { ...(state.value ? { state: state.value } : { state: 'all' }), ...(vehicleId.value ? { vehicle: vehicleId.value } : {}) } })
  load()
})
watch(adminOk, (ok) => { if (ok) load() }, { immediate: true })

const vehicleItems = computed(() => [{ title: 'すべての車両', value: null as string | null }, ...store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id as string | null }))])
const fmt = (t: string | null) => fmtDateTime(t, store.displayTz, false)
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <div class="text-h6">計測計画</div>
      <v-spacer />
      <v-btn v-if="adminOk" color="primary" variant="tonal" to="/plans/new" data-test="plans-new">下書きを作成</v-btn>
    </div>
    <AdminGate>
      <v-alert type="info" variant="tonal" density="compact" class="mb-3 text-body-2">
        AI（MCP）や Web で作られた計画案を確認し、承認・却下します。承認は計画を許可するだけで、端末への配送・適用は別の段階です。
        実車への配送機能はありません（模擬端末のみ）。
      </v-alert>
      <div class="d-flex flex-wrap ga-2 align-center mb-2">
        <v-chip-group v-model="state" mandatory selected-class="text-primary" data-test="plans-filter">
          <v-chip v-for="f in FILTERS" :key="String(f.value)" :value="f.value" size="small" label variant="outlined" :data-test="`plans-filter-${f.value ?? 'all'}`">{{ f.text }}</v-chip>
        </v-chip-group>
        <v-spacer />
        <v-select v-model="vehicleId" :items="vehicleItems" density="compact" hide-details style="max-width: 260px" :prepend-inner-icon="icons.vehicle" data-test="plans-vehicle" />
        <v-btn :icon="icons.refresh" variant="text" size="small" title="再読み込み" data-test="plans-reload" @click="load" />
      </div>
      <StateBlock :loading="loading" :error="error" :empty="!plans.length" empty-text="該当する計測計画はありません">
        <v-alert v-if="truncated" type="warning" variant="tonal" density="compact" class="mb-2" data-test="plans-truncated">
          件数の上限に達したため、古い計画は表示されていません。状態や車両で絞り込んでください。
        </v-alert>
        <v-table density="compact" data-test="plans-table">
          <thead>
            <tr><th>状態</th><th>目的</th><th>車両</th><th class="text-end">項目</th><th>検証</th><th>作成</th><th>期限</th></tr>
          </thead>
          <tbody>
            <tr v-for="p in plans" :key="p.plan_revision_id" class="row" data-test="plans-row" :data-id="p.plan_revision_id" @click="router.push(`/plans/${p.plan_revision_id}`)">
              <td><PlanStateChip :state="p.state" /></td>
              <td class="purpose">
                <router-link :to="`/plans/${p.plan_revision_id}`" @click.stop>{{ p.purpose }}</router-link>
                <div class="text-caption text-medium-emphasis">改訂 {{ p.revision_number }}<span v-if="p.base_plan_revision_id">（変更案）</span></div>
              </td>
              <td>{{ p.vehicle_display_name }}</td>
              <td class="text-end">{{ p.parameter_count }}</td>
              <td>
                <v-chip size="x-small" label variant="tonal" :color="p.validation_ok ? 'success' : 'error'">{{ p.validation_ok ? 'OK' : 'エラーあり' }}</v-chip>
              </td>
              <td><div>{{ fmt(p.created_at) }}</div><div class="text-caption text-medium-emphasis">{{ actorText(p.created_by) }}</div></td>
              <td class="text-caption">
                <template v-if="p.state === 'draft'">下書き {{ fmt(p.draft_expires_at) }}</template>
                <template v-else-if="p.approval_expires_at">承認 {{ fmt(p.approval_expires_at) }}</template>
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
.purpose { max-width: 360px; word-break: break-word; }
</style>
