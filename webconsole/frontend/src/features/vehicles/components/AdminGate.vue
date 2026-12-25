<script setup lang="ts">
// Shows management controls only when the admin API is reachable. Read features never
// depend on it, so the message says that browsing keeps working.
import { tx } from '@/shared/i18n'
import { computed } from 'vue'
import { store } from '@/shared/store'

const state = computed(() => store.status?.admin ?? null)
const MESSAGE: Record<string, string> = {
  disabled: tx('vehicles.managingVehiclesAndDevicesIs'),
  unavailable: tx('vehicles.vehiclesAndDevicesCannotBe'),
}
</script>

<template>
  <slot v-if="state === 'ok'" />
  <v-alert v-else-if="store.statusError" type="error" variant="tonal" data-test="admin-gate">
    {{ tx('common.cannotGetTheServerStatus2') }}
  </v-alert>
  <v-alert v-else type="warning" variant="tonal" data-test="admin-gate" :data-admin="state ?? 'unknown'">
    {{ MESSAGE[state ?? ''] ?? tx('vehicles.cannotCheckTheStatusOf') }}
  </v-alert>
</template>
