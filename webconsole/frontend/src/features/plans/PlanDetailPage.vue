<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { deviceName } from '@/shared/deviceName'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'
import { icons } from '@/shared/icons'
import StateBlock from '@/shared/components/StateBlock.vue'
import AdminGate from './components/AdminGate.vue'
import PlanStateChip from './components/PlanStateChip.vue'
import PlanLifecycle from './components/PlanLifecycle.vue'
import ApprovePanel from './components/ApprovePanel.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import IssuePanel from './components/IssuePanel.vue'
import { errorText, isUuid, plansApi } from './api'
import {
  actorText, APPROVAL_LABEL, applyText, availabilityLabel, deliveryText, diffParameters, groupHash,
  problemText, qualityText, rateText, STATE_LABEL,
} from './model'
import type { PlanDetail } from './types'

const route = useRoute()
const router = useRouter()
const planId = computed(() => String(route.params.id ?? ''))
const plan = ref<PlanDetail | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
/** result of the last operation, kept until the next one (so it is not lost on reload) */
const notice = ref<{ type: 'success' | 'error' | 'info'; text: string } | null>(null)
const dialog = ref<'reject' | 'revoke' | null>(null)
const busy = ref(false)
const adminOk = computed(() => store.status?.admin === 'ok')

async function load() {
  if (!adminOk.value) return
  if (!isUuid(planId.value)) { error.value = tx('plans.thePlanIdIsInvalid'); plan.value = null; return }
  loading.value = true; error.value = null
  try { plan.value = await plansApi.detail(planId.value) } catch (e) { plan.value = null; error.value = errorText(e) } finally { loading.value = false }
}
watch([planId, adminOk], () => { notice.value = null; load() }, { immediate: true })

const can = (a: string) => !!plan.value?.available_actions.includes(a as never)
const diff = computed(() => plan.value ? diffParameters(plan.value.base?.parameters, plan.value.parameters) : [])
const errors = computed(() => plan.value?.validation.problems.filter((p) => p.severity === 'error') ?? [])
const warnings = computed(() => plan.value?.validation.problems.filter((p) => p.severity === 'warning') ?? [])
const fmt = (t: string | null | undefined) => fmtDateTime(t ?? null, store.displayTz, false)
const DIFF_LABEL = { added: tx('plans.added'), removed: tx('plans.removed'), rate_changed: tx('plans.rateChanged'), same: '' } as const

function audited(ok: boolean) { return ok ? '' : tx('plans.theActionCouldNotBe') }

async function onApproved(msg: string) { notice.value = { type: 'success', text: msg }; await load() }
async function onActionError(msg: string) { notice.value = { type: 'error', text: msg }; await load() }

async function decide(reason: string | null) {
  if (!plan.value || !dialog.value) return
  const kind = dialog.value
  busy.value = true
  try {
    const r = kind === 'reject' ? await plansApi.reject(plan.value.plan_revision_id, reason) : await plansApi.revoke(plan.value.plan_revision_id, reason)
    const extra = kind === 'revoke' && r.cancelled_command_ids?.length ? tx('plans.withdrewWaitingChangesIfThe', { count: r.cancelled_command_ids.length }) : ''
    notice.value = { type: 'success', text: tx('plans.joinDoneDetailNote', { done: kind === 'reject' ? tx('plans.rejected') : tx('plans.withdrawn'), detail: extra, note: audited(r.audit_recorded) }) }
  } catch (e) {
    notice.value = { type: 'error', text: tx('plans.failed', { action: kind === 'reject' ? tx('plans.reject') : tx('plans.withdraw'), message: errorText(e) }) }
  } finally {
    busy.value = false; dialog.value = null
    await load()
  }
}
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <v-btn :prepend-icon="icons.prev" variant="text" size="small" to="/plans" data-test="plan-back">{{ tx('plans.list') }}</v-btn>
      <v-spacer />
      <v-btn v-if="adminOk" :icon="icons.refresh" variant="text" size="small" :title="tx('common.reload')" data-test="plan-reload" @click="load" />
    </div>
    <AdminGate>
      <v-alert v-if="notice" :type="notice.type" variant="tonal" density="compact" closable class="mb-3" data-test="plan-notice" @click:close="notice = null">{{ notice.text }}</v-alert>
      <StateBlock :loading="loading && !plan" :error="error" :empty="false">
        <template v-if="plan">
          <v-row density="compact">
            <!-- summary -->
            <v-col cols="12" lg="7">
              <v-card class="h-100" data-test="plan-summary">
                <v-card-title class="d-flex align-center flex-wrap ga-2 text-subtitle-1">
                  <PlanStateChip :state="plan.state" size="default" />
                  <span class="purpose" data-test="plan-purpose">{{ plan.purpose }}</span>
                </v-card-title>
                <v-card-text>
                  <div class="text-body-2 mb-3">{{ STATE_LABEL[plan.state]?.help }}</div>
                  <dl class="kv">
                    <dt>{{ tx('common.vehicle') }}</dt><dd>{{ plan.vehicle_display_name }}</dd>
                    <dt>{{ tx('plans.version') }}</dt><dd>{{ tx('plans.version2', { number: plan.revision_number }) }}</dd>
                    <dt>{{ tx('plans.created') }}</dt><dd>{{ tx('common.joinUnitKind', { unit: fmt(plan.created_at), kind: actorText(plan.created_by) }) }}</dd>
                    <dt>{{ tx('plans.draftExpires') }}</dt><dd>{{ fmt(plan.draft_expires_at) }}</dd>
                    <dt>{{ tx('plans.approval') }}</dt><dd>{{ plan.approval.basis === 'direct_request' ? tx('plans.notNeededAcceptedAutomatically') : APPROVAL_LABEL[plan.approval.state] ?? plan.approval.state }}<span v-if="plan.approval.expires_at">{{ tx('plans.sendBefore', { time: fmt(plan.approval.expires_at) }) }}</span></dd>
                    <dt>{{ tx('plans.fingerprint') }}</dt>
                    <dd>
                      <span class="mono hash" data-test="plan-confirm-hash">{{ groupHash(plan.confirm_hash) }}</span>
                      <div v-if="can('approve')" class="text-caption text-medium-emphasis">{{ tx('plans.enterTheFirst12Digits') }}</div>
                    </dd>
                  </dl>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- actions -->
            <v-col cols="12" lg="5">
              <v-card class="h-100" data-test="plan-actions">
                <v-card-title class="text-subtitle-1">{{ tx('plans.actions') }}</v-card-title>
                <v-card-text>
                  <div v-if="plan.state === 'draft' || plan.state === 'expired' || plan.state === 'superseded'" class="mb-4">
                    <v-btn color="primary" variant="flat" :to="`/plans/new?base=${plan.plan_revision_id}`" data-test="plan-use">{{ tx('plans.changeMeasurementBasedOnThis') }}</v-btn>
                  </div>
                  <ApprovePanel v-if="can('approve')" :plan="plan" @done="onApproved" @failed="onActionError" />
                  <v-alert v-else-if="plan.state === 'draft' && !plan.validation.ok" type="error" variant="tonal" density="compact" class="mb-3" data-test="plan-cannot-approve">
                    {{ tx('plans.someParametersCannotBeUsed') }}
                  </v-alert>
                  <IssuePanel v-if="can('issue')" :plan="plan" class="mb-3" @done="onApproved" @failed="onActionError" />
                  <div class="d-flex flex-wrap ga-2">
                    <v-btn v-if="can('reject')" color="warning" variant="outlined" data-test="plan-reject" @click="dialog = 'reject'">{{ tx('plans.reject2') }}</v-btn>
                    <v-btn v-if="can('revoke')" color="warning" variant="outlined" data-test="plan-revoke" @click="dialog = 'revoke'">{{ tx('plans.withdraw2') }}</v-btn>
                  </div>
                  <div v-if="!plan.available_actions.length" class="text-body-2 text-medium-emphasis" data-test="plan-no-actions">{{ tx('plans.noActionsAvailable') }}</div>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- lifecycle -->
            <v-col cols="12">
              <v-card data-test="plan-progress">
                <v-card-title class="text-subtitle-1 text-wrap">{{ tx('plans.progress') }}</v-card-title>
                <v-card-text>
                  <PlanLifecycle :plan="plan" />
                  <v-table v-if="plan.commands.length" density="compact" class="mt-3" data-test="plan-commands">
                    <thead><tr><th>{{ tx('common.registered') }}</th><th>{{ tx('common.device') }}</th><th>{{ tx('plans.sending') }}</th><th>{{ tx('plans.deviceReport') }}</th><th>{{ tx('plans.measurementCheck') }}</th><th>{{ tx('common.expires') }}</th></tr></thead>
                    <tbody>
                      <tr v-for="c in plan.commands" :key="c.command_id">
                        <td class="mono text-caption">{{ c.command_id.slice(0, 8) }}</td>
                        <td class="text-caption" :title="c.device_id">{{ deviceName(c.device_id) }}</td>
                        <td>{{ deliveryText(String(c.stages.delivery), plan.outcome) }}</td>
                        <td>{{ applyText(c.stages.application) }}<div v-if="c.result_reason" class="text-caption">{{ c.result_reason }}</div></td>
                        <td>{{ qualityText(c.stages.quality) }}</td>
                        <td class="text-caption">{{ fmt(c.expires_at) }}</td>
                      </tr>
                    </tbody>
                  </v-table>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- validation -->
            <v-col v-if="plan.validation.problems.length" cols="12">
              <v-alert :type="errors.length ? 'error' : 'warning'" variant="tonal" data-test="plan-validation">
                <div class="mb-1">{{ errors.length ? tx('plans.cannotBeUsedAsIs') : tx('plans.note') }}</div>
                <ul class="pl-4">
                  <li v-for="(p, i) in [...errors, ...warnings]" :key="i">{{ problemText(p) }}</li>
                </ul>
              </v-alert>
            </v-col>

            <!-- parameters / diff -->
            <v-col cols="12">
              <v-card data-test="plan-parameters">
                <v-card-title class="text-subtitle-1">{{ tx('plans.parameters', { note: plan.base ? tx('plans.beforeAfter') : '' }) }}</v-card-title>
                <v-table density="compact">
                  <thead><tr><th>ID</th><th>{{ tx('common.name2') }}</th><th>{{ tx('common.unit') }}</th><th>{{ tx('common.type') }}</th><th>{{ tx('plans.readable') }}</th><th v-if="plan.base">{{ tx('plans.before') }}</th><th>{{ tx('plans.rate') }}</th><th v-if="plan.base">{{ tx('plans.change') }}</th></tr></thead>
                  <tbody>
                    <tr v-for="r in diff" :key="r.parameter_id" :class="`diff-${r.kind}`" :data-test="`plan-param-${r.parameter_id}`" :data-kind="r.kind">
                      <td class="mono">{{ r.parameter_id }}</td>
                      <td>{{ r.name ?? '—' }}</td>
                      <td>{{ r.unit ?? '—' }}</td>
                      <td>{{ plan.parameters.find((p) => p.parameter_id === r.parameter_id)?.sensor_kind ?? '—' }}</td>
                      <td>
                        <template v-for="p in [plan.parameters.find((x) => x.parameter_id === r.parameter_id)]" :key="r.parameter_id">
                          <v-chip v-if="p" size="x-small" label variant="tonal" :color="availabilityLabel(p.availability, p.verified).tone">{{ availabilityLabel(p.availability, p.verified).text }}</v-chip>
                          <span v-else>—</span>
                        </template>
                      </td>
                      <td v-if="plan.base">{{ rateText(r.before) }}</td>
                      <td>{{ rateText(r.after) }}</td>
                      <td v-if="plan.base">{{ DIFF_LABEL[r.kind] }}</td>
                    </tr>
                  </tbody>
                </v-table>
              </v-card>
            </v-col>

            <!-- history -->
            <v-col cols="12" lg="6">
              <v-card class="h-100" data-test="plan-history">
                <v-card-title class="text-subtitle-1">{{ tx('plans.approvalHistory') }}</v-card-title>
                <v-table density="compact">
                  <thead><tr><th>{{ tx('plans.decision') }}</th><th>{{ tx('common.time') }}</th><th>{{ tx('plans.decidedBy') }}</th><th>{{ tx('plans.reason') }}</th></tr></thead>
                  <tbody>
                    <tr v-for="(h, i) in plan.history" :key="i">
                      <td>{{ { approved: h.decided_by?.automatic ? tx('plans.acceptedAutomatically') : tx('plans.approval'), rejected: tx('plans.reject'), revoked: tx('common.canceled') }[h.decision] ?? h.decision }}</td>
                      <td>{{ fmt(h.decided_at) }}</td>
                      <td class="text-caption">{{ actorText(h.decided_by) }}</td>
                      <td class="text-caption">{{ h.decided_by?.automatic ? '—' : h.reason ?? '—' }}</td>
                    </tr>
                    <tr v-if="!plan.history.length"><td colspan="4" class="text-medium-emphasis">{{ tx('plans.noHistory') }}</td></tr>
                  </tbody>
                </v-table>
              </v-card>
            </v-col>
            <v-col cols="12" lg="6">
              <v-card class="h-100" data-test="plan-revisions">
                <v-card-title class="text-subtitle-1">{{ tx('plans.otherVersions') }}</v-card-title>
                <v-list density="compact">
                  <v-list-item v-for="r in plan.task_revisions" :key="r.plan_revision_id" :to="`/plans/${r.plan_revision_id}`"
                               :active="r.plan_revision_id === plan.plan_revision_id" :title="tx('plans.version2', { number: r.revision_number })" :subtitle="fmt(r.created_at)" />
                </v-list>
              </v-card>
            </v-col>
          </v-row>
          <ConfirmDialog :model-value="dialog !== null" :busy="busy"
                         :title="dialog === 'reject' ? tx('plans.rejectThisPlan') : tx('plans.withdrawThisChange')"
                         :text="dialog === 'reject' ? tx('plans.rejectsThisCannotBeUndone', { purpose: plan.purpose }) : tx('plans.withdrawsIfTheDeviceHas', { purpose: plan.purpose })"
                         :confirm-text="dialog === 'reject' ? tx('plans.reject3') : tx('plans.withdraw3')"
                         @update:model-value="(v) => { if (!v) dialog = null }" @confirm="decide" />
        </template>
      </StateBlock>
    </AdminGate>
  </div>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 6px 16px; margin: 0; }
.kv dt { opacity: 0.75; font-size: 0.875rem; }
.kv dd { margin: 0; min-width: 0; word-break: break-all; }
.hash { font-size: 1.15rem; letter-spacing: 0.06em; font-weight: 600; }
.purpose { word-break: break-word; white-space: normal; }
.diff-added td { background: rgba(var(--v-theme-success), 0.08); }
.diff-removed td { background: rgba(var(--v-theme-error), 0.08); text-decoration: line-through; }
.diff-rate_changed td { background: rgba(var(--v-theme-warning), 0.08); }
@media (max-width: 600px) { .kv { grid-template-columns: 1fr; gap: 2px 0; } .kv dd { margin-bottom: 8px; } }
</style>
