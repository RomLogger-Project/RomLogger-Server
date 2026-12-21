<script setup lang="ts">
import { icons } from '@/shared/icons'
defineProps<{ message: string | null }>()
defineEmits<{ close: [] }>()
</script>
<template>
  <v-alert v-if="message" type="error" variant="tonal" density="compact" closable :icon="icons.error" class="my-2"
           data-test="admin-error" @click:close="$emit('close')">{{ message }}</v-alert>
</template>
