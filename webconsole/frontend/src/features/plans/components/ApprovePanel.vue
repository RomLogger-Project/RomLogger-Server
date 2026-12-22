<script setup lang="ts">
// Approval form. The content-hash prefix must be typed by the user: the field starts empty,
// is never pre-filled, and the button stays disabled until it matches. The server re-checks.
import { computed, ref, watch } from 'vue'
import { errorText, plansApi } from '../api'
import { APPROVAL_OPTIONS, checkConfirm, CONFIRM_HINT, hasUnverified, normalizeConfirm } from '../model'
import type { PlanDetail } from '../types'

const props = defineProps<{ plan: PlanDetail }>()
const emit = defineEmits<{ done: [string]; failed: [string] }>()

const confirm = ref('')
const approvalSeconds = ref(3600)
const acceptUnverified = ref(false)
const reason = ref('')
const busy = ref(false)
watch(() => props.plan.plan_revision_id, () => { confirm.value = ''; acceptUnverified.value = false; reason.value = '' })

const check = computed(() => checkConfirm(confirm.value, props.plan.content_hash))
const needsAccept = computed(() => hasUnverified(props.plan.validation.problems))
const ready = computed(() => check.value === 'ok' && (!needsAccept.value || acceptUnverified.value) && !busy.value)

async function approve() {
  if (!ready.value) return
  busy.value = true
  try {
    const r = await plansApi.approve(props.plan.plan_revision_id, {
      confirm_hash: normalizeConfirm(confirm.value), approval_seconds: approvalSeconds.value,
      accept_unverified: needsAccept.value && acceptUnverified.value, reason: reason.value.trim() || null,
    })
    confirm.value = ''
    const unv = r.accepted_unverified_parameter_ids.length ? `未確認項目 ${r.accepted_unverified_parameter_ids.join(', ')} を承諾しました。` : ''
    emit('done', `承認しました。${unv}端末への配送・適用はまだ行われていません。${r.audit_recorded ? '' : '（監査記録を書き込めませんでした）'}`)
  } catch (e) {
    emit('failed', `承認できませんでした：${errorText(e)}`)
  } finally { busy.value = false }
}
</script>

<template>
  <div class="mb-4" data-test="approve-panel">
    <div class="text-subtitle-2 mb-1">手動で承認する（通常は不要）</div>
    <div class="text-body-2 mb-2">内容を確認したら、内容ハッシュの先頭12桁を入力してください。</div>
    <v-text-field v-model="confirm" label="内容ハッシュ（先頭12桁以上）" density="compact" class="mono"
                  autocomplete="off" spellcheck="false" maxlength="64" data-test="approve-confirm"
                  :hint="CONFIRM_HINT[check]" persistent-hint
                  :error="check === 'mismatch' || check === 'not_hex'" />
    <v-checkbox v-if="needsAccept" v-model="acceptUnverified" density="compact" hide-details color="warning" class="mt-2" data-test="approve-accept-unverified"
                label="読み取り未確認の項目を含むことを承知のうえ承認する" />
    <div class="d-flex flex-wrap ga-2 mt-2">
      <v-select v-model="approvalSeconds" :items="APPROVAL_OPTIONS" item-title="text" item-value="value" label="承認の有効期間" density="compact" hide-details style="max-width: 180px" data-test="approve-seconds" />
      <v-text-field v-model="reason" label="理由（任意）" density="compact" hide-details maxlength="500" data-test="approve-reason" />
    </div>
    <v-btn class="mt-3" color="primary" variant="flat" :disabled="!ready" :loading="busy" data-test="approve-submit" @click="approve">承認する</v-btn>
    <div class="text-caption text-medium-emphasis mt-1">同じ車両で承認中の別の計画は、承認すると完了扱いになります。</div>
  </div>
</template>
