<script setup lang="ts">
import type { RunItem } from '@/shared/api'

defineProps<{ run: RunItem }>()
</script>

<template>
  <div v-if="run.spans_midnight || run.real_overlaps_with.length" class="d-flex flex-wrap ga-1">
    <v-chip v-if="run.spans_midnight" size="x-small" color="info" variant="tonal" label data-test="badge-midnight">
      日付またぎ {{ run.local_start_date.slice(5) }}→{{ run.local_end_date.slice(5) }}
    </v-chip>
    <v-chip v-if="run.real_overlaps_with.length" size="x-small" color="warning" variant="tonal" label data-test="badge-overlap"
            title="同じ時間帯に別の記録があります">
      重複 {{ run.real_overlaps_with.length }}
    </v-chip>
  </div>
</template>
