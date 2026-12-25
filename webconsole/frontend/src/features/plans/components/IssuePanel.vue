<script setup lang="ts">
// Queue an approved plan for ONE permitted device (API name: simulated_devices, historical).
// Permission is given per device by the operator CLI; without it there is no button.
import { tx } from '@/shared/i18n'
import { deviceItems, deviceName } from '@/shared/deviceName'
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
    emit('done', tx('plans.registeredToSendToThe', { time: fmtDateTime(r.expires_at, store.displayTz, false), note: r.audit_recorded ? '' : tx('plans.theActionCouldNotBe') }))
  } catch (e) {
    emit('failed', tx('plans.couldNotRegister', { message: errorText(e) }))
  } finally { busy.value = false }
}
</script>

<template>
  <div data-test="issue-panel">
    <div class="text-subtitle-2 mb-1">{{ tx('plans.sendToDevice') }}</div>
    <template v-if="devices.length">
      <v-select v-if="devices.length > 1" v-model="deviceId" :items="deviceItems(devices.map((d) => d.device_id))"
                :label="tx('common.device')" density="compact" hide-details class="mb-2" data-test="issue-device" />
      <div v-else class="text-body-2 mb-2">{{ tx('common.device') }} <span :title="devices[0].device_id">{{ deviceName(devices[0].device_id) }}</span></div>
      <v-alert v-if="!plan.delivery.command_claim_enabled || !plan.delivery.simulated_delivery_enabled" type="info" variant="tonal" density="compact" class="mb-2 text-body-2" data-test="issue-flags-off">
        {{ tx('plans.remoteChangesAreDisabledOn') }}
      </v-alert>
      <div class="text-caption text-medium-emphasis mb-2">{{ tx('plans.itExpiresIfTheDevice') }}</div>
      <v-btn color="primary" variant="tonal" :disabled="!selected || busy" :loading="busy" data-test="issue-submit" @click="issue">{{ tx('plans.sendToDevice2') }}</v-btn>
    </template>
    <div v-else-if="anyPermitted" class="text-body-2 text-medium-emphasis" data-test="issue-all-queued">
      {{ tx('plans.thisPlanIsAlreadyRegistered') }}
    </div>
    <div v-else class="text-body-2 text-medium-emphasis" data-test="issue-none">
      {{ tx('plans.thisVehicleHasNoDevice') }}
    </div>
  </div>
</template>
