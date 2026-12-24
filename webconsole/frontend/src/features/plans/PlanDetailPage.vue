<script setup lang="ts">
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
  if (!isUuid(planId.value)) { error.value = '計画IDの形式が不正です'; plan.value = null; return }
  loading.value = true; error.value = null
  try { plan.value = await plansApi.detail(planId.value) } catch (e) { plan.value = null; error.value = errorText(e) } finally { loading.value = false }
}
watch([planId, adminOk], () => { notice.value = null; load() }, { immediate: true })

const can = (a: string) => !!plan.value?.available_actions.includes(a as never)
const diff = computed(() => plan.value ? diffParameters(plan.value.base?.parameters, plan.value.parameters) : [])
const errors = computed(() => plan.value?.validation.problems.filter((p) => p.severity === 'error') ?? [])
const warnings = computed(() => plan.value?.validation.problems.filter((p) => p.severity === 'warning') ?? [])
const fmt = (t: string | null | undefined) => fmtDateTime(t ?? null, store.displayTz, false)
const DIFF_LABEL = { added: '追加', removed: '削除', rate_changed: '周期変更', same: '' } as const

function audited(ok: boolean) { return ok ? '' : '（操作は確定しましたが、監査記録を書き込めませんでした）' }

async function onApproved(msg: string) { notice.value = { type: 'success', text: msg }; await load() }
async function onActionError(msg: string) { notice.value = { type: 'error', text: msg }; await load() }

async function decide(reason: string | null) {
  if (!plan.value || !dialog.value) return
  const kind = dialog.value
  busy.value = true
  try {
    const r = kind === 'reject' ? await plansApi.reject(plan.value.plan_revision_id, reason) : await plansApi.revoke(plan.value.plan_revision_id, reason)
    const extra = kind === 'revoke' && r.cancelled_command_ids?.length ? `配送待ちだった ${r.cancelled_command_ids.length} 件を取り消しました。端末が既に取得していた場合、その結果は「不明」になります。` : ''
    notice.value = { type: 'success', text: `${kind === 'reject' ? '却下しました' : '配送を取り消しました'}。${extra}${audited(r.audit_recorded)}` }
  } catch (e) {
    notice.value = { type: 'error', text: `${kind === 'reject' ? '却下' : '配送取消'}できませんでした：${errorText(e)}` }
  } finally {
    busy.value = false; dialog.value = null
    await load()
  }
}
</script>

<template>
  <div>
    <div class="d-flex align-center flex-wrap ga-2 mb-2">
      <v-btn :prepend-icon="icons.prev" variant="text" size="small" to="/plans" data-test="plan-back">一覧</v-btn>
      <div class="text-h6">計測計画の詳細</div>
      <v-spacer />
      <v-btn v-if="adminOk" :icon="icons.refresh" variant="text" size="small" title="再読み込み" data-test="plan-reload" @click="load" />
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
                    <dt>車両</dt><dd>{{ plan.vehicle_display_name }}</dd>
                    <dt>改訂</dt><dd>{{ plan.revision_number }}<span v-if="plan.base" class="text-medium-emphasis">（改訂元あり・下に変更前後を表示）</span></dd>
                    <dt>作成</dt><dd>{{ fmt(plan.created_at) }} ・ {{ actorText(plan.created_by) }}</dd>
                    <dt>下書きの期限</dt><dd>{{ fmt(plan.draft_expires_at) }}</dd>
                    <dt>承認</dt><dd>{{ plan.approval.basis === 'direct_request' ? '不要（技術検証のみで自動受付）' : APPROVAL_LABEL[plan.approval.state] ?? plan.approval.state }}<span v-if="plan.approval.expires_at">（配送の期限 {{ fmt(plan.approval.expires_at) }}）</span></dd>
                    <dt>能力スナップショット</dt><dd class="mono text-caption">{{ plan.capability_snapshot_id ?? 'なし（読み取り確認の根拠がありません）' }}</dd>
                    <dt>内容ハッシュ</dt>
                    <dd>
                      <span class="mono hash" data-test="plan-confirm-hash">{{ groupHash(plan.confirm_hash) }}</span>
                      <div v-if="can('approve')" class="text-caption text-medium-emphasis">手動で承認するときだけ、この先頭12桁を入力します。</div>
                    </dd>
                  </dl>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- actions -->
            <v-col cols="12" lg="5">
              <v-card class="h-100" data-test="plan-actions">
                <v-card-title class="text-subtitle-1">操作</v-card-title>
                <v-card-text>
                  <div v-if="plan.state === 'draft' || plan.state === 'expired' || plan.state === 'superseded'" class="mb-4">
                    <v-btn color="primary" variant="flat" :to="`/plans/new?base=${plan.plan_revision_id}`" data-test="plan-use">この内容をもとに計測を変更する</v-btn>
                    <div class="text-caption text-medium-emphasis mt-1">項目と周期を確認する画面へ進みます。承認やハッシュの入力は不要です。</div>
                  </div>
                  <ApprovePanel v-if="can('approve')" :plan="plan" @done="onApproved" @failed="onActionError" />
                  <v-alert v-else-if="plan.state === 'draft' && !plan.validation.ok" type="error" variant="tonal" density="compact" class="mb-3" data-test="plan-cannot-approve">
                    検証エラーがあるため、このままでは使えません。内容を直して変更するか、却下してください。
                  </v-alert>
                  <IssuePanel v-if="can('issue')" :plan="plan" class="mb-3" @done="onApproved" @failed="onActionError" />
                  <div class="d-flex flex-wrap ga-2">
                    <v-btn v-if="can('reject')" color="warning" variant="outlined" data-test="plan-reject" @click="dialog = 'reject'">却下…</v-btn>
                    <v-btn v-if="can('revoke')" color="warning" variant="outlined" data-test="plan-revoke" @click="dialog = 'revoke'">配送を取り消す…</v-btn>
                  </div>
                  <div v-if="!plan.available_actions.length" class="text-body-2 text-medium-emphasis" data-test="plan-no-actions">この計画に対して今できる操作はありません。</div>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- lifecycle -->
            <v-col cols="12">
              <v-card data-test="plan-progress">
                <v-card-title class="text-subtitle-1 text-wrap">進行状況（配送・端末の報告・観測は別の段階です）</v-card-title>
                <v-card-text>
                  <PlanLifecycle :plan="plan" />
                  <v-table v-if="plan.commands.length" density="compact" class="mt-3" data-test="plan-commands">
                    <thead><tr><th>配送登録</th><th>端末</th><th>配送</th><th>端末の報告</th><th>観測確認</th><th>期限</th></tr></thead>
                    <tbody>
                      <tr v-for="c in plan.commands" :key="c.command_id">
                        <td class="mono text-caption">{{ c.command_id.slice(0, 8) }}</td>
                        <td class="mono text-caption">{{ c.device_id.slice(0, 8) }}</td>
                        <td>{{ deliveryText(String(c.stages.delivery), plan.outcome) }}</td>
                        <td>{{ applyText(c.stages.application) }}<div v-if="c.result_reason" class="text-caption">{{ c.result_reason }}</div></td>
                        <td>{{ qualityText(c.stages.quality) }}</td>
                        <td class="text-caption">{{ fmt(c.expires_at) }}</td>
                      </tr>
                    </tbody>
                  </v-table>
                  <div class="text-caption text-medium-emphasis mt-2">
                    変更されるのは読み取る項目と周期だけです。Server の配送機能：<span data-test="delivery-switch">{{ plan.delivery.command_claim_enabled && plan.delivery.simulated_delivery_enabled ? '有効' : '無効' }}</span>。
                    端末の報告だけでは計測できたことになりません。観測確認が「計画どおりの観測を確認」になるまでは未確認です。
                  </div>
                </v-card-text>
              </v-card>
            </v-col>

            <!-- validation -->
            <v-col v-if="plan.validation.problems.length" cols="12">
              <v-alert :type="errors.length ? 'error' : 'warning'" variant="tonal" data-test="plan-validation">
                <div class="mb-1">{{ errors.length ? '検証エラー（このままでは使えません）' : '注意' }}</div>
                <ul class="pl-4">
                  <li v-for="(p, i) in [...errors, ...warnings]" :key="i">{{ problemText(p) }}</li>
                </ul>
              </v-alert>
            </v-col>

            <!-- parameters / diff -->
            <v-col cols="12">
              <v-card data-test="plan-parameters">
                <v-card-title class="text-subtitle-1">計測項目{{ plan.base ? '（変更前 → 変更後）' : '' }}</v-card-title>
                <v-table density="compact">
                  <thead><tr><th>ID</th><th>名称</th><th>単位</th><th>種別</th><th>読み取り</th><th v-if="plan.base">変更前</th><th>周期</th><th v-if="plan.base">変更</th></tr></thead>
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
                <v-card-title class="text-subtitle-1">判断の履歴</v-card-title>
                <v-table density="compact">
                  <thead><tr><th>判断</th><th>時刻</th><th>判断者</th><th>理由</th></tr></thead>
                  <tbody>
                    <tr v-for="(h, i) in plan.history" :key="i">
                      <td>{{ { approved: h.decided_by?.automatic ? '自動受付' : '承認', rejected: '却下', revoked: '取消' }[h.decision] ?? h.decision }}</td>
                      <td>{{ fmt(h.decided_at) }}</td>
                      <td class="text-caption">{{ actorText(h.decided_by) }}</td>
                      <td class="text-caption">{{ h.decided_by?.automatic ? '技術検証に合格' : h.reason ?? '—' }}</td>
                    </tr>
                    <tr v-if="!plan.history.length"><td colspan="4" class="text-medium-emphasis">まだ判断されていません</td></tr>
                  </tbody>
                </v-table>
              </v-card>
            </v-col>
            <v-col cols="12" lg="6">
              <v-card class="h-100" data-test="plan-revisions">
                <v-card-title class="text-subtitle-1">同じタスクの改訂</v-card-title>
                <v-list density="compact">
                  <v-list-item v-for="r in plan.task_revisions" :key="r.plan_revision_id" :to="`/plans/${r.plan_revision_id}`"
                               :active="r.plan_revision_id === plan.plan_revision_id" :title="`改訂 ${r.revision_number}`" :subtitle="fmt(r.created_at)" />
                </v-list>
              </v-card>
            </v-col>
          </v-row>
          <ConfirmDialog :model-value="dialog !== null" :busy="busy"
                         :title="dialog === 'reject' ? 'この計画案を却下しますか？' : 'この計画の配送を取り消しますか？'"
                         :text="dialog === 'reject' ? `「${plan.purpose}」を却下します。却下した計画は承認できなくなります。` : `「${plan.purpose}」の配送を取り消します。適用済みの設定は元に戻りません。端末が既に取得していた場合、端末側で動作しなかったことは保証できません。`"
                         :confirm-text="dialog === 'reject' ? '却下する' : '配送を取り消す'"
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
