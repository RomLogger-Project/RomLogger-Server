<script setup lang="ts">
// Add a user, or change the role / password / state of another user.
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { ApiError } from '@/shared/api'
import { ROLE_LABEL, type Role } from '@/shared/auth'
import { authApi, type AuthSettings, type AuthUserRow } from '@/shared/authApi'
import { newPasswordProblems } from '@/features/auth/login'
import { settingsErrorMessage } from './access'

const props = defineProps<{ user: AuthUserRow | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [AuthSettings] }>()
const username = ref('')
const role = ref<Role>('viewer')
const active = ref(true)
const password = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const ROLES = (['viewer', 'owner'] as Role[]).map((r) => ({ value: r, title: ROLE_LABEL[r] }))

watch(open, (o) => {
  password.value = ''
  if (!o) return
  username.value = props.user?.username ?? ''
  role.value = props.user?.role ?? 'viewer'
  active.value = !props.user?.disabled
  error.value = null
})
/** A new user needs a password; for an existing one an empty field changes nothing. */
const passwordProblem = computed(() => password.value || !props.user ? newPasswordProblems(password.value)[0] : undefined)
const ready = computed(() => !!username.value.trim() && !passwordProblem.value)

async function save() {
  if (!ready.value || busy.value) return
  busy.value = true; error.value = null
  const u = props.user
  try {
    let result: AuthSettings | null = null
    if (!u) result = await authApi.createUser(username.value.trim(), role.value, password.value)
    else {
      if (role.value !== u.role || active.value === u.disabled) result = await authApi.updateUser(u.id, role.value, !active.value)
      if (password.value) result = await authApi.resetPassword(u.id, password.value)
    }
    if (result) emit('saved', result)
    open.value = false
  } catch (e) {
    error.value = e instanceof ApiError ? settingsErrorMessage(e.code, e.message) : settingsErrorMessage('unknown')
  } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="460" persistent>
    <v-card data-test="user-dialog">
      <v-card-title class="text-subtitle-1">{{ user ? tx('access.editUser', { username: user.username }) : tx('access.addUser') }}</v-card-title>
      <v-card-text>
        <v-form @submit.prevent="save">
          <v-text-field v-if="!user" v-model="username" :label="tx('common.username')" autocapitalize="none" spellcheck="false" autocomplete="off" variant="outlined" density="compact" maxlength="64" data-test="user-name" />
          <v-select v-model="role" :items="ROLES" :label="tx('access.role')" :hint="tx('access.roleText')" persistent-hint class="mb-3" variant="outlined" density="compact" data-test="user-role-select" />
          <v-text-field v-model="password" :label="user ? tx('access.newPasswordIfChanging') : tx('common.password')" :hint="password ? passwordProblem : tx('access.passwordLength')" persistent-hint
                        type="password" autocomplete="new-password" variant="outlined" density="compact" maxlength="256" data-test="user-password" />
          <v-switch v-if="user" v-model="active" color="primary" density="compact" hide-details :label="tx('access.canLogIn')" data-test="user-active" />
          <button type="submit" hidden />
        </v-form>
        <p v-if="user && (password || !active)" class="text-body-2 text-warning mt-2 mb-0">{{ tx('access.userWillBeLoggedOut') }}</p>
        <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mt-3" data-test="user-error">{{ error }}</v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" :disabled="!ready" data-test="user-save" @click="save">{{ user ? tx('common.save') : tx('access.add') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
