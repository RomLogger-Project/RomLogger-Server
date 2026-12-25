<script setup lang="ts">
// Common loading / error / empty display so every page states its condition explicitly.
import { tx } from '@/shared/i18n'
import { icons } from '@/shared/icons'
defineProps<{ loading?: boolean; error?: string | null; empty?: boolean; emptyText?: string }>()
</script>

<template>
  <div v-if="loading" class="pa-6 d-flex align-center ga-3" data-test="state-loading">
    <v-progress-circular indeterminate size="22" /> {{ tx('common.loading') }}
  </div>
  <v-alert v-else-if="error" type="error" variant="tonal" :icon="icons.error" class="my-2" data-test="state-error">
    {{ error }}
  </v-alert>
  <v-alert v-else-if="empty" type="info" variant="tonal" class="my-2" data-test="state-empty">
    {{ emptyText ?? tx('common.noData') }}
  </v-alert>
  <slot v-else />
</template>
