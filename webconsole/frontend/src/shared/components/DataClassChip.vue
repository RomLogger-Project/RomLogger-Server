<script setup lang="ts">
// Real/test label of data. Shown only while test data is turned on (情報・設定).
import { icons } from '@/shared/icons'
import { store } from '@/shared/store'
const props = defineProps<{ value: string; size?: 'x-small' | 'small' | 'default' }>()
const LABEL: Record<string, string> = {
  real: '実測', synthetic: '試験', real_only: '実測', synthetic_only: '試験のみ', mixed: '実測＋試験', no_observations: 'データなし', unknown: '区分不明',
}
const color = () => (props.value.startsWith('synthetic') ? 'synthetic' : props.value === 'mixed' ? 'warning' : props.value === 'no_observations' || props.value === 'unknown' ? 'grey' : 'real')
</script>
<template>
  <v-chip v-if="store.testData" :size="size ?? 'small'" :color="color()" variant="tonal" label
          :prepend-icon="value.startsWith('synthetic') ? icons.synthetic : value === 'unknown' ? icons.help : icons.real">{{ LABEL[value] ?? value }}</v-chip>
</template>
