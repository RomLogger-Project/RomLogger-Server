<script setup lang="ts">
// /login: rendered without the main nav/app bar. What it offers comes from
// GET /api/auth/config (mode local / hybrid / sso_only, setup_required). Passwords live
// only in this component's refs and are cleared after each attempt.
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/shared/api'
import { auth, safeRedirect, setSession, type AuthConfig } from '@/shared/auth'
import { authApi, startSso } from '@/shared/authApi'
import { ensureSession } from '@/app/router'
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

async function loadConfig() {
  configError.value = null
  try { config.value = await authApi.config() } catch (e) {
    configError.value = e instanceof ApiError && e.status === 0 ? 'サーバーに接続できません。' : 'ログイン設定を取得できません。'
  }
}

onMounted(async () => {
  await ensureSession()
  // Already logged in and nothing to report: continue to the requested page.
  if (auth.session && !callbackError.value && !expired.value) { await router.replace(target.value); return }
  await loadConfig()
})

async function submit() {
  if (!canSubmit.value) return
  busy.value = true; error.value = null
  try {
    const s = await authApi.login(username.value.trim(), password.value)
    password.value = ''
    setSession(s)
    await router.replace(target.value)
  } catch (e) {
    password.value = ''
    error.value = loginErrorMessage(e instanceof ApiError ? e.code : 'unknown')
  } finally {
    busy.value = false
  }
}

async function sso() {
  ssoBusy.value = true; error.value = null
  try { await startSso('login') } catch (e) {
    error.value = loginErrorMessage(e instanceof ApiError ? e.code : 'unknown')
    ssoBusy.value = false
  }
}
</script>

<template>
  <v-main class="login-bg">
    <v-container class="d-flex justify-center align-center" style="min-height: 100dvh">
      <v-card class="login-card w-100" max-width="420" data-test="login-card">
        <v-card-title class="pt-5">
          <div class="text-h6 font-weight-bold">RomLogger <span class="text-body-2">Web Console</span></div>
          <div class="text-body-2 text-medium-emphasis">ログイン</div>
        </v-card-title>
        <v-card-text>
          <v-alert v-if="expired && !auth.session" type="warning" variant="tonal" density="compact" class="mb-3" data-test="login-expired">
            {{ EXPIRED_MESSAGE }}
          </v-alert>
          <v-alert v-if="callbackError" type="error" variant="tonal" density="compact" class="mb-3" data-test="login-callback-error">
            {{ callbackError }}
          </v-alert>
          <v-alert v-if="auth.session" type="info" variant="tonal" density="compact" class="mb-3" data-test="login-already">
            {{ auth.session.user.username }} としてログイン中です。
            <div class="mt-2"><v-btn size="small" variant="outlined" :to="target">続ける</v-btn></div>
          </v-alert>

          <v-alert v-if="configError" type="error" variant="tonal" density="compact" data-test="login-config-error">
            {{ configError }}
            <div class="mt-2"><v-btn size="small" variant="outlined" :prepend-icon="icons.refresh" @click="loadConfig">再試行</v-btn></div>
          </v-alert>
          <div v-else-if="!view && !auth.session" class="d-flex justify-center pa-6"><v-progress-circular indeterminate /></div>

          <template v-else-if="view && !auth.session">
            <!-- no owner yet: CLI guidance only, no form, no setup endpoint -->
            <div v-if="view.setup" data-test="login-setup">
              <v-alert type="info" variant="tonal" density="compact" class="mb-3">初期設定が必要です。まだ利用者が登録されていません。</v-alert>
              <p class="text-body-2 mb-2">サーバー管理者がサーバー上で次のコマンドを実行し、最初のオーナーを作成してください（パスワードは画面に表示されない入力で設定します）。</p>
              <pre class="cmd mono" data-test="login-setup-command">{{ SETUP_COMMAND }}</pre>
              <p class="text-body-2 mt-2 mb-0">作成後にこのページを再読み込みすると、ログインできます。Web からの初期登録や既定パスワードはありません。</p>
            </div>

            <template v-else>
              <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3" data-test="login-error" role="alert">{{ error }}</v-alert>

              <v-form v-if="view.showForm" data-test="login-form" @submit.prevent="submit">
                <v-text-field v-model="username" label="ユーザー名" name="username" autocomplete="username" autocapitalize="none"
                              spellcheck="false" :prepend-inner-icon="icons.account" variant="outlined" density="comfortable"
                              data-test="login-username" />
                <v-text-field v-model="password" label="パスワード" name="password" type="password" autocomplete="current-password"
                              :prepend-inner-icon="icons.key" variant="outlined" density="comfortable" data-test="login-password" />
                <v-btn type="submit" color="primary" block size="large" :loading="busy" :disabled="!canSubmit" :prepend-icon="icons.login"
                       data-test="login-submit">ログイン</v-btn>
              </v-form>

              <div v-if="view.showForm && (view.showSso || view.ssoUnavailable)" class="d-flex align-center my-4 text-caption text-medium-emphasis">
                <v-divider /><span class="mx-3 text-no-wrap flex-shrink-0">または</span><v-divider />
              </div>

              <v-btn v-if="view.showSso" block size="large" variant="outlined" :loading="ssoBusy" :prepend-icon="icons.access"
                     data-test="login-sso" @click="sso">{{ view.ssoLabel }} でログイン</v-btn>
              <v-alert v-else-if="view.ssoUnavailable" type="warning" variant="tonal" density="compact" data-test="login-sso-unavailable">
                {{ SSO_UNAVAILABLE_NOTE }}
              </v-alert>
              <p v-if="!view.showForm && !view.showSso && !view.ssoUnavailable" class="text-body-2 mb-0" data-test="login-none">
                現在ログインできる方法がありません。サーバー管理者に連絡してください。
              </p>
            </template>
          </template>
        </v-card-text>
        <v-card-text class="text-caption text-medium-emphasis pt-0">
          パスワードやトークンはこのブラウザに保存しません。共有の端末では使用後にログアウトしてください。
        </v-card-text>
      </v-card>
    </v-container>
  </v-main>
</template>

<style scoped>
.cmd { background: rgba(var(--v-theme-on-surface), 0.06); padding: 8px 10px; border-radius: 6px; white-space: pre-wrap; word-break: break-all; font-size: 0.85rem; margin: 0; }
</style>
