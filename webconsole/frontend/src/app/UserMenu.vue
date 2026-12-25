<script setup lang="ts">
// App-bar account menu: who is logged in, role, method, password change, logout.
import { tx } from '@/shared/i18n'
import { ref } from 'vue'
import { auth, METHOD_LABEL, ROLE_LABEL } from '@/shared/auth'
import { authApi } from '@/shared/authApi'
import { toLogin } from './router'
import { icons } from '@/shared/icons'
import PasswordDialog from './PasswordDialog.vue'

defineProps<{ themeLabel?: string | null }>()
const emit = defineEmits<{ cycleTheme: [] }>()
const pwOpen = ref(false)
const changed = ref(false)
const busy = ref(false)

async function logout() {
  busy.value = true
  // Leave regardless of the answer: an expired session is logged out anyway.
  try { await authApi.logout() } catch { /* ignore */ }
  busy.value = false
  await toLogin()
}
</script>

<template>
  <v-menu v-if="auth.session" location="bottom end">
    <template #activator="{ props }">
      <v-btn v-bind="props" icon variant="text" :aria-label="tx('common.account')" :title="auth.session.user.username" data-test="user-menu">
        <v-icon :icon="icons.account" />
      </v-btn>
    </template>
    <v-card min-width="240" data-test="user-menu-card">
      <v-card-text class="pb-2">
        <div class="text-subtitle-2" data-test="user-name">{{ auth.session.user.username }}</div>
        <div class="text-caption text-medium-emphasis">
          <span data-test="user-role" :data-role="auth.session.user.role">{{ ROLE_LABEL[auth.session.user.role] ?? auth.session.user.role }}</span>
          {{ tx('common.loginMethod') }} <span data-test="user-method">{{ METHOD_LABEL[auth.session.method] ?? auth.session.method }}</span>
        </div>
        <div v-if="changed" class="text-caption text-success mt-1" data-test="pw-changed">{{ tx('common.passwordChanged') }}</div>
      </v-card-text>
      <v-divider />
      <v-list density="compact">
        <v-list-item v-if="auth.session.method !== 'oidc'" :prepend-icon="icons.key" :title="tx('common.changePassword')" data-test="menu-password" @click="pwOpen = true" />
        <v-list-item v-if="themeLabel" :prepend-icon="icons.theme" :title="tx('common.theme') + themeLabel" data-test="menu-theme" @click.stop="emit('cycleTheme')" />
        <v-list-item :prepend-icon="icons.logout" :title="tx('common.logOut')" :disabled="busy" data-test="menu-logout" @click="logout" />
      </v-list>
    </v-card>
  </v-menu>
  <PasswordDialog v-model="pwOpen" @changed="changed = true" />
</template>
