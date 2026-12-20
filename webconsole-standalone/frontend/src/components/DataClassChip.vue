<script setup lang="ts">
import { icons } from '../lib/icons'
const props = defineProps<{ value: string; size?: 'x-small' | 'small' | 'default' }>()
const LABEL: Record<string, string> = {
  real: '実測', synthetic: '合成', real_only: '実測', synthetic_only: '合成のみ', mixed: '実測+合成', no_observations: '観測なし',
}
const color = () => (props.value.startsWith('synthetic') ? 'synthetic' : props.value === 'mixed' ? 'warning' : props.value === 'no_observations' ? 'grey' : 'real')
</script>
<template>
  <v-chip :size="size ?? 'small'" :color="color()" variant="tonal" label
          :prepend-icon="value.startsWith('synthetic') ? icons.synthetic : icons.real">{{ LABEL[value] ?? value }}</v-chip>
</template>
