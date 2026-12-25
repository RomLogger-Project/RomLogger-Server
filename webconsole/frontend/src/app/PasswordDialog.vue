<script setup lang="ts">
// Password change (local accounts only). On success the server revokes all of the user's
// sessions and returns a new one; we replace the in-memory session/CSRF token with it.
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { ApiError } from '@/shared/api'
import { setSession } from '@/shared/auth'
import { authApi } from '@/shared/authApi'
import { passwordProblems } from '@/features/auth/login'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; changed: [] }>()
const current = ref('')
const next = ref('')
const confirm = ref('')
const busy = ref(false)
const touched = ref(false)
const error = ref<string | null>(null)

function reset() { current.value = ''; next.value = ''; confirm.value = ''; touched.value = false; error.value = null }
watch(() => props.modelValue, (v) => { if (!v) reset() })

const problems = computed(() => passwordProblems(current.value, next.value, confirm.value))
const ERR: Record<string, string> = {
  invalid_credentials: tx('common.theCurrentPasswordIsIncorrect'),
  too_many_attempts: tx('common.tooManyFailedAttemptsPlease'),
  password_not_set: tx('common.thisAccountHasNoPassword'),
  weak_password: tx('common.theNewPasswordDoesNot'),
  csrf_rejected: tx('common.reloadThePageAndTry'),
}

async function submit() {
  touched.value = true
  if (problems.value.length) return
  busy.value = true; error.value = null
  try {
    const s = await authApi.changePassword(current.value, next.value)
    setSession(s)
    emit('changed')
    emit('update:modelValue', false)
  } catch (e) {
    const code = e instanceof ApiError ? e.code : 'unknown'
    error.value = ERR[code] ?? (e instanceof ApiError && e.status !== 0 ? tx('common.couldNotChangeThePassword', { message: e.message }) : tx('common.couldNotChangeThePassword2'))
    current.value = ''
  } finally { busy.value = false }
}
</script>

<template>
  <v-dialog :model-value="modelValue" max-width="460" persistent @update:model-value="emit('update:modelValue', $event)">
    <v-card data-test="password-dialog">
      <v-card-title class="text-subtitle-1">{{ tx('common.changePassword') }}</v-card-title>
      <v-card-text>
        <v-form @submit.prevent="submit">
          <v-text-field v-model="current" :label="tx('common.currentPassword')" type="password" autocomplete="current-password" variant="outlined" density="compact" data-test="pw-current" />
          <v-text-field v-model="next" :label="tx('common.newPassword12256Characters')" type="password" autocomplete="new-password" variant="outlined" density="compact" counter maxlength="256" data-test="pw-new" />
          <v-text-field v-model="confirm" :label="tx('common.newPasswordAgain')" type="password" autocomplete="new-password" variant="outlined" density="compact" data-test="pw-confirm" />
          <v-alert v-if="touched && problems.length" type="warning" variant="tonal" density="compact" class="mb-2" data-test="pw-problems">
            <div v-for="p in problems" :key="p">{{ p }}</div>
          </v-alert>
          <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-2" data-test="pw-error">{{ error }}</v-alert>
          <div class="text-caption text-medium-emphasis">{{ tx('common.youWillBeLoggedOut') }}</div>
          <button type="submit" hidden />
        </v-form>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" data-test="pw-cancel" @click="emit('update:modelValue', false)">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" data-test="pw-submit" @click="submit">{{ tx('common.change') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
