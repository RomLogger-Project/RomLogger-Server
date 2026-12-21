<script setup lang="ts">
import { STATE_LABEL } from '../model'
import type { PlanState } from '../types'
const props = defineProps<{ state: PlanState; size?: 'x-small' | 'small' | 'default' }>()
const label = () => STATE_LABEL[props.state] ?? { text: props.state, tone: 'grey', help: '' }
</script>
<template>
  <v-chip :size="size ?? 'small'" :color="label().tone" variant="tonal" label :title="label().help"
          data-test="plan-state" :data-state="state">{{ label().text }}</v-chip>
</template>
