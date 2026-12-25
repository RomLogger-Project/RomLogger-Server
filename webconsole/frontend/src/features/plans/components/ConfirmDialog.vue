<script setup lang="ts">
// Confirmation with an optional reason, for reject / revoke. The caller performs the call.
import { tx } from '@/shared/i18n'
import { ref, watch } from 'vue'
const props = defineProps<{ modelValue: boolean; title: string; text: string; confirmText: string; busy?: boolean; color?: string }>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; confirm: [string | null] }>()
const reason = ref('')
watch(() => props.modelValue, (v) => { if (v) reason.value = '' })
</script>

<template>
  <v-dialog :model-value="modelValue" max-width="520" persistent @update:model-value="emit('update:modelValue', $event)">
    <v-card data-test="confirm-dialog">
      <v-card-title class="text-subtitle-1">{{ title }}</v-card-title>
      <v-card-text>
        <p class="text-body-2 mb-3">{{ text }}</p>
        <v-text-field v-model="reason" :label="tx('plans.reasonOptionalUpTo500')" counter="500" maxlength="500" density="compact" data-test="confirm-reason" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" data-test="confirm-cancel" @click="emit('update:modelValue', false)">{{ tx('common.cancel') }}</v-btn>
        <v-btn :color="color ?? 'warning'" variant="flat" :loading="busy" data-test="confirm-ok" @click="emit('confirm', reason.trim() || null)">{{ confirmText }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
