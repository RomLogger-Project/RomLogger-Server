<script setup lang="ts">
// /login: rendered without the main nav/app bar. What it offers comes from
// GET /api/auth/config (mode local / hybrid / sso_only, setup_required). Passwords live
// only in this component's refs and are cleared after each attempt.
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/shared/api'
import { auth, isServerPage, safeRedirect, setSession, type AuthConfig, type Session } from '@/shared/auth'
import { authApi, startSso } from '@/shared/authApi'
import { ensureSession } from '@/app/router'
import SetupForm from './SetupForm.vue'
import BrandMark from '@/app/BrandMark.vue'
import LanguageSelect from '@/shared/components/LanguageSelect.vue'
import { icons } from '@/shared/icons'
import {
  EXPIRED_MESSAGE, SETUP_COMMAND, SSO_UNAVAILABLE_NOTE, callbackErrorMessage, loginErrorMessage, loginView,
} from './login'

const route = useRoute()
const router = useRouter()

const config = ref<AuthConfig | null>(null)
const configError = ref<string | null>(null)
const username = ref('')
const password = ref('')
const busy = ref(false)
const ssoBusy = ref(false)
const error = ref<string | null>(null)

const view = computed(() => config.value ? loginView(config.value) : null)
const expired = computed(() => route.query.expired === '1')
const callbackError = computed(() => callbackErrorMessage(route.query.error))
const target = computed(() => safeRedirect(route.query.redirect))
const canSubmit = computed(() => !!username.value.trim() && !!password.value && !busy.value)

async function proceed() {
  // Not a route of this app: leave it, so the server answers.
  if (isServerPage(target.value)) window.location.assign(target.value)
  else await router.replace(target.value)
}
async function setupDone(s: Session) { setSession(s); await proceed() }

async function loadConfig() {
  configError.value = null
  try { config.value = await authApi.config() } catch (e) {
    configError.value = e instanceof ApiError && e.status === 0 ? tx('common.cannotConnectToTheServer') : tx('auth.cannotGetTheLoginSettings')
  }
}

onMounted(async () => {
  await ensureSession()
  // Already logged in and nothing to report: continue to the requested page.
  if (auth.session && !callbackError.value && !expired.value) { await proceed(); return }
  await loadConfig()
})

async function submit() {
  if (!canSubmit.value) return
  busy.value = true; error.value = null
  try {
    const s = await authApi.login(username.value.trim(), password.value)
    password.value = ''
    setSession(s)
    await proceed()
  } catch (e) {
    password.value = ''
    error.value = loginErrorMessage(e instanceof ApiError ? e.code : 'unknown')
  } finally {
    busy.value = false
  }
}

async function sso() {
  ssoBusy.value = true; error.value = null
  try { await startSso('login', target.value) } catch (e) {
    error.value = loginErrorMessage(e instanceof ApiError ? e.code : 'unknown')
    ssoBusy.value = false
  }
}
</script>

<template>
  <v-main class="login-bg">
    <v-container class="d-flex justify-center align-center" style="min-height: 100dvh">
      <v-card class="login-card w-100" max-width="420" data-test="login-card">
        <v-card-title class="pt-5 plain-title">
          <BrandMark :size="44" class="mb-3" />
          <div class="text-body-2 text-medium-emphasis">{{ view?.setup ? tx('auth.setup') : tx('auth.logIn') }}</div>
        </v-card-title>
        <v-card-text>
          <v-alert v-if="expired && !auth.session" type="warning" variant="tonal" density="compact" class="mb-3" data-test="login-expired">
            {{ EXPIRED_MESSAGE }}
          </v-alert>
          <v-alert v-if="callbackError" type="error" variant="tonal" density="compact" class="mb-3" data-test="login-callback-error">
            {{ callbackError }}
          </v-alert>
          <v-alert v-if="auth.session" type="info" variant="tonal" density="compact" class="mb-3" data-test="login-already">
            {{ tx('auth.youAreLoggedInAs', { username: auth.session.user.username }) }}
            <div class="mt-2"><v-btn size="small" variant="outlined" @click="proceed">{{ tx('auth.continue') }}</v-btn></div>
          </v-alert>

          <v-alert v-if="configError" type="error" variant="tonal" density="compact" data-test="login-config-error">
            {{ configError }}
            <div class="mt-2"><v-btn size="small" variant="outlined" :prepend-icon="icons.refresh" @click="loadConfig">{{ tx('auth.retry') }}</v-btn></div>
          </v-alert>
          <div v-else-if="!view && !auth.session" class="d-flex justify-center pa-6"><v-progress-circular indeterminate /></div>

          <template v-else-if="view && !auth.session">
            <SetupForm v-if="view.setup && config?.browser_setup" @done="setupDone" />
            <!-- no owner yet and no setup in the browser: CLI guidance only -->
            <div v-else-if="view.setup" data-test="login-setup">
              <v-alert type="info" variant="tonal" density="compact" class="mb-3">{{ tx('auth.noUsersAreRegisteredYet') }}</v-alert>
              <p class="text-body-2 mb-2">{{ tx('auth.runThisCommandOnThe') }}</p>
              <pre class="cmd mono" data-test="login-setup-command">{{ SETUP_COMMAND }}</pre>
              <p class="text-body-2 mt-2 mb-0">{{ tx('auth.thenReloadThisPageAnd') }}</p>
            </div>

            <template v-else>
              <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3" data-test="login-error" role="alert">{{ error }}</v-alert>

              <v-form v-if="view.showForm" data-test="login-form" @submit.prevent="submit">
                <v-text-field v-model="username" :label="tx('common.username')" name="username" autocomplete="username" autocapitalize="none"
                              spellcheck="false" :prepend-inner-icon="icons.account" variant="outlined" density="comfortable"
                              data-test="login-username" />
                <v-text-field v-model="password" :label="tx('common.password')" name="password" type="password" autocomplete="current-password"
                              :prepend-inner-icon="icons.key" variant="outlined" density="comfortable" data-test="login-password" />
                <v-btn type="submit" color="primary" variant="flat" block size="large" :loading="busy" :disabled="!canSubmit" :prepend-icon="icons.login"
                       data-test="login-submit">{{ tx('auth.logIn') }}</v-btn>
              </v-form>

              <div v-if="view.showForm && (view.showSso || view.ssoUnavailable)" class="d-flex align-center my-4 text-caption text-medium-emphasis">
                <v-divider /><span class="mx-3 text-no-wrap flex-shrink-0">{{ tx('auth.or') }}</span><v-divider />
              </div>

              <v-btn v-if="view.showSso" block size="large" variant="outlined" :loading="ssoBusy" :prepend-icon="icons.access"
                     data-test="login-sso" @click="sso">{{ tx('auth.logInWith', { provider: view.ssoLabel }) }}</v-btn>
              <v-alert v-else-if="view.ssoUnavailable" type="warning" variant="tonal" density="compact" data-test="login-sso-unavailable">
                {{ SSO_UNAVAILABLE_NOTE }}
              </v-alert>
              <p v-if="!view.showForm && !view.showSso && !view.ssoUnavailable" class="text-body-2 mb-0" data-test="login-none">
                {{ tx('auth.noLoginMethodIsAvailable') }}
              </p>
            </template>
          </template>
        </v-card-text>
        <v-card-text class="pt-0 d-flex justify-end"><LanguageSelect /></v-card-text>
      </v-card>
    </v-container>
  </v-main>
</template>

<style scoped>
.cmd { background: rgba(var(--v-theme-on-surface), 0.06); padding: 8px 10px; border-radius: 6px; white-space: pre-wrap; word-break: break-all; font-size: 0.85rem; margin: 0; }
</style>
