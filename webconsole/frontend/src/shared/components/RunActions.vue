<script setup lang="ts">
import { icons } from '@/shared/icons'

defineProps<{ runId: string; size: 'x-small' | 'small' }>()
</script>

<template>
  <div class="d-flex flex-wrap ga-1">
    <v-btn :size="size" color="primary" :prepend-icon="icons.analysis" :to="{ path: '/analysis', query: { run: runId } }" data-test="run-action-analysis">解析</v-btn>
    <v-btn :size="size" :prepend-icon="icons.trips" :to="{ path: '/trips', query: { run: runId } }" data-test="run-action-trips">走行</v-btn>
    <v-btn :size="size" :prepend-icon="icons.export" :to="{ path: '/export', query: { run: runId } }" data-test="run-action-export">CSV</v-btn>
    <v-btn :size="size" :to="'/runs/' + runId" data-test="run-action-detail">詳細</v-btn>
  </div>
</template>
