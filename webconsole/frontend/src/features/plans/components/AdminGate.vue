<script setup lang="ts">
// Management screens render only when the admin API is reachable; otherwise they say why
// and offer no operation (the read-only features keep working).
import { tx } from '@/shared/i18n'
import { computed } from 'vue'
import { store } from '@/shared/store'
const admin = computed(() => store.status?.admin ?? null)
</script>
<template>
  <slot v-if="admin === 'ok'" />
  <v-alert v-else-if="!store.loaded" type="info" variant="tonal" density="compact">{{ tx('common.loading') }}</v-alert>
  <v-alert v-else type="warning" variant="tonal" data-test="plans-admin-off">
    <template v-if="admin === 'disabled'">{{ tx('plans.changingMeasurementAndDisplayIs') }}</template>
    <template v-else-if="admin === 'unavailable'">{{ tx('plans.measurementAndDisplayCannotBe') }}</template>
    <template v-else>{{ tx('common.cannotGetTheServerStatus2') }}</template>
  </v-alert>
</template>
