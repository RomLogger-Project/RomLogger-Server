<script setup lang="ts">
// Queue an approved plan for ONE permitted device (API name: simulated_devices, historical).
// Permission is given per device by the operator CLI; without it there is no button.
import { computed, ref } from 'vue'
import { errorText, plansApi } from '../api'
import type { PlanDetail } from '../types'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'

const props = defineProps<{ plan: PlanDetail }>()
const emit = defineEmits<{ done: [string]; failed: [string] }>()
// One delivery per plan and device (approval.issue_apply_command): a device that already has
// a command in any non-closed status cannot be queued again, so it is not offered.
const CLOSED = new Set(['rejected', 'failed', 'expired', 'cancelled'])
const busyDevices = computed(() => new Set(props.plan.commands.filter((c) => !CLOSED.has(c.status)).map((c) => c.device_id)))
const devices = computed(() => props.plan.delivery.simulated_devices.filter((d) => !busyDevices.value.has(d.device_id)))
const anyPermitted = computed(() => props.plan.delivery.simulated_devices.length > 0)
const deviceId = ref<string | null>(null)
const busy = ref(false)
const selected = computed(() => deviceId.value ?? (devices.value.length === 1 ? devices.value[0].device_id : null))

async function issue() {
  if (!selected.value) return
  busy.value = true
  try {
    const r = await plansApi.issue(props.plan.plan_revision_id, { device_id: selected.value, expires_in_seconds: 900, expected_profile_revision_id: null })
    emit('done', `端末への送信を登録しました（送信待ち、期限 ${fmtDateTime(r.expires_at, store.displayTz, false)}）。${r.audit_recorded ? '' : '（操作の履歴は保存できませんでした）'}`)
  } catch (e) {
    emit('failed', `送信を登録できませんでした：${errorText(e)}`)
  } finally { busy.value = false }
}
</script>

<template>
  <div data-test="issue-panel">
    <div class="text-subtitle-2 mb-1">端末への送信</div>
    <template v-if="devices.length">
      <v-select v-if="devices.length > 1" v-model="deviceId" :items="devices.map((d) => ({ title: d.device_id, value: d.device_id }))"
                label="端末" density="compact" hide-details class="mb-2 mono" data-test="issue-device" />
      <div v-else class="text-body-2 mb-2">端末 <span class="mono">{{ devices[0].device_id.slice(0, 8) }}</span></div>
      <v-alert v-if="!plan.delivery.command_claim_enabled || !plan.delivery.simulated_delivery_enabled" type="info" variant="tonal" density="compact" class="mb-2 text-body-2" data-test="issue-flags-off">
        サーバーで遠隔変更が無効になっているため、登録しても端末には届きません。
      </v-alert>
      <div class="text-caption text-medium-emphasis mb-2">15分以内に端末が受け取らないと期限切れになります。その場合は、もう一度登録してください。</div>
      <v-btn color="primary" variant="tonal" :disabled="!selected || busy" :loading="busy" data-test="issue-submit" @click="issue">端末へ送信する</v-btn>
    </template>
    <div v-else-if="anyPermitted" class="text-body-2 text-medium-emphasis" data-test="issue-all-queued">
      この計画は、すでに端末への送信を登録しています。
    </div>
    <div v-else class="text-body-2 text-medium-emphasis" data-test="issue-none">
      この車両に、遠隔変更を許可した端末がありません。許可はサーバーのコマンドで行います。
    </div>
  </div>
</template>
