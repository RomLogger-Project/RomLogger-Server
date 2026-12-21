<script setup lang="ts">
import { icons } from '@/shared/icons'
const props = defineProps<{ value: string; size?: 'x-small' | 'small' | 'default' }>()
const LABEL: Record<string, string> = {
  real: '実測', synthetic: '合成', real_only: '実測', synthetic_only: '合成のみ', mixed: '実測+合成', no_observations: '観測なし', unknown: '区分不明',
}
const color = () => (props.value.startsWith('synthetic') ? 'synthetic' : props.value === 'mixed' ? 'warning' : props.value === 'no_observations' || props.value === 'unknown' ? 'grey' : 'real')
</script>
<template>
  <v-chip :size="size ?? 'small'" :color="color()" variant="tonal" label
          :prepend-icon="value.startsWith('synthetic') ? icons.synthetic : value === 'unknown' ? icons.help : icons.real">{{ LABEL[value] ?? value }}</v-chip>
</template>
