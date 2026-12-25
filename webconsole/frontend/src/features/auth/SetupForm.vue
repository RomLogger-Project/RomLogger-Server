<script setup lang="ts">
// First start: create the owner with the code from the server log.
import { tx } from '@/shared/i18n'
import { computed, ref } from 'vue'
import { ApiError } from '@/shared/api'
import type { Session } from '@/shared/auth'
import { authApi } from '@/shared/authApi'
import { SETUP_LOG_COMMAND, newPasswordProblems, setupErrorMessage } from './login'

const emit = defineEmits<{ done: [Session] }>()
const code = ref('')
const username = ref('')
const password = ref('')
const confirm = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const problem = computed(() => newPasswordProblems(password.value)[0])
const mismatch = computed(() => !!confirm.value && confirm.value !== password.value)
const ready = computed(() => !!code.value.trim() && !!username.value.trim() && !problem.value && confirm.value === password.value && !busy.value)

async function submit() {
  if (!ready.value) return
  busy.value = true; error.value = null
  try { emit('done', await authApi.setup(code.value.trim(), username.value.trim(), password.value)) } catch (e) {
    error.value = setupErrorMessage(e instanceof ApiError ? e.code : 'unknown')
  } finally { busy.value = false }
}
</script>

<template>
  <v-form data-test="setup-form" @submit.prevent="submit">
    <p class="text-body-2 mb-2">{{ tx('auth.createTheFirstUser') }}</p>
    <pre class="cmd mono mb-4">{{ SETUP_LOG_COMMAND }}</pre>
    <v-text-field v-model="code" :label="tx('auth.setupCode')" placeholder="XXXXX-XXXXX" autocomplete="off" autocapitalize="characters" spellcheck="false" variant="outlined" density="comfortable" maxlength="20" data-test="setup-code" />
    <v-text-field v-model="username" :label="tx('common.username')" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" variant="outlined" density="comfortable" maxlength="64" data-test="setup-username" />
    <v-text-field v-model="password" :label="tx('common.password')" type="password" autocomplete="new-password" :hint="password && problem ? problem : tx('access.passwordLength')" persistent-hint class="mb-2" variant="outlined" density="comfortable" maxlength="256" data-test="setup-password" />
    <v-text-field v-model="confirm" :label="tx('auth.passwordAgain')" type="password" autocomplete="new-password" :error-messages="mismatch ? [tx('auth.thePasswordsDoNotMatch')] : []" variant="outlined" density="comfortable" maxlength="256" data-test="setup-confirm" />
    <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3" role="alert" data-test="setup-error">{{ error }}</v-alert>
    <v-btn type="submit" color="primary" variant="flat" block size="large" :loading="busy" :disabled="!ready" data-test="setup-submit">{{ tx('auth.start') }}</v-btn>
  </v-form>
</template>

<style scoped>
.cmd { background: rgba(var(--v-theme-on-surface), 0.06); padding: 8px 10px; border-radius: 6px; white-space: pre-wrap; word-break: break-all; font-size: 0.85rem; margin: 0; }
</style>
