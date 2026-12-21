<script setup lang="ts">
// Plan → approval → delivery queue → device ACK/apply → observation, shown as separate steps
// so that "approved" is never read as "delivered" or "applied".
import { computed } from 'vue'
import { mdiCheckCircle, mdiCircleOutline, mdiCloseCircleOutline, mdiMinusCircleOutline, mdiProgressClock } from '@mdi/js'
import { lifecycle, type StepState } from '../model'
import type { PlanDetail } from '../types'

const props = defineProps<{ plan: PlanDetail }>()
const steps = computed(() => lifecycle(props.plan))
const ICON: Record<StepState, string> = { done: mdiCheckCircle, current: mdiProgressClock, todo: mdiCircleOutline, stopped: mdiCloseCircleOutline, na: mdiMinusCircleOutline }
const COLOR: Record<StepState, string> = { done: 'success', current: 'info', todo: 'grey', stopped: 'warning', na: 'grey' }
</script>

<template>
  <ol class="steps" data-test="plan-lifecycle">
    <li v-for="s in steps" :key="s.key" :data-test="`step-${s.key}`" :data-state="s.state">
      <v-icon :icon="ICON[s.state]" :color="COLOR[s.state]" size="small" />
      <div>
        <div class="text-subtitle-2">{{ s.title }}</div>
        <div class="text-caption text-medium-emphasis">{{ s.text }}</div>
      </div>
    </li>
  </ol>
</template>

<style scoped>
.steps { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 6px; }
.steps li { display: flex; gap: 8px; align-items: flex-start; border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 6px; padding: 6px 10px; }
</style>
