<script setup lang="ts">
// /settings/access (owner): login mode, OIDC status (read-only, from server env vars),
// SSO link for the current account, users and SSO unlink. The server enforces owner +
// CSRF on every call; this page never shows or sends a secret.
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ApiError } from '@/shared/api'
import { auth, MODE_LABEL, ROLE_LABEL, type AuthMode } from '@/shared/auth'
import { authApi, startSso, type AuthSettings, type AuthUserRow } from '@/shared/authApi'
import { toLogin } from '@/app/router'
import { store } from '@/shared/store'
import { fmtDateTime } from '@/shared/time'
import { icons } from '@/shared/icons'
import { RECOVERY_COMMAND } from '@/features/auth/login'
import { MODES, fmtScopes, modeOptions, settingsErrorMessage, switchEffect } from './access'

const route = useRoute()
const settings = ref<AuthSettings | null>(null)
const loadError = ref<string | null>(null)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(route.query.linked === '1' ? 'このアカウントを SSO と連携しました。' : null)

const selected = ref<AuthMode | null>(null)
const confirmMode = ref(false)
const busy = ref(false)
const linkBusy = ref(false)
const unlinkTarget = ref<AuthUserRow | null>(null)

const options = computed(() => settings.value ? modeOptions(settings.value) : [])
const optionOf = (m: AuthMode) => options.value.find((o) => o.mode === m)
const effect = computed(() => settings.value && selected.value && auth.session
  ? switchEffect(settings.value.mode, selected.value, auth.session.method) : null)
const myId = computed(() => auth.session?.user.id)

function errText(e: unknown): string {
  return e instanceof ApiError ? settingsErrorMessage(e.code, e.message) : settingsErrorMessage('unknown')
}

async function load() {
  loadError.value = null
  try {
    settings.value = await authApi.settings()
    selected.value = null
  } catch (e) { if (!(e instanceof ApiError && e.status === 401)) loadError.value = errText(e) }
}
onMounted(load)

async function applyMode() {
  if (!selected.value || !effect.value) return
  busy.value = true; actionError.value = null
  const selfLogout = effect.value.selfLogout
  try {
    settings.value = await authApi.setMode(selected.value)
    confirmMode.value = false
    if (selfLogout) { await toLogin(); return }
    notice.value = `ログイン方法を「${MODE_LABEL[settings.value.mode]}」に変更しました。`
    selected.value = null
  } catch (e) {
    actionError.value = errText(e)
    confirmMode.value = false
  } finally { busy.value = false }
}

async function link() {
  linkBusy.value = true; actionError.value = null
  try { await startSso('link') } catch (e) { actionError.value = errText(e); linkBusy.value = false }
}

async function unlink() {
  const u = unlinkTarget.value
  if (!u) return
  busy.value = true; actionError.value = null
  const self = u.id === myId.value && auth.session?.method === 'oidc'
  try {
    settings.value = await authApi.unlink(u.id)
    unlinkTarget.value = null
    if (self) { await toLogin(); return }
    notice.value = `${u.username} の SSO 連携を解除しました。`
  } catch (e) {
    actionError.value = errText(e)
    unlinkTarget.value = null
  } finally { busy.value = false }
}
</script>

<template>
  <div data-test="access-page">

    <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-3" data-test="access-notice" @click:close="notice = null">{{ notice }}</v-alert>
    <v-alert v-if="actionError" type="error" variant="tonal" density="compact" closable class="mb-3" data-test="access-error" @click:close="actionError = null">{{ actionError }}</v-alert>
    <v-alert v-if="loadError" type="error" variant="tonal" class="mb-3" data-test="access-load-error">
      {{ loadError }}
      <div class="mt-2"><v-btn size="small" variant="outlined" :prepend-icon="icons.refresh" @click="load">再読み込み</v-btn></div>
    </v-alert>
    <div v-else-if="!settings" class="pa-6"><v-progress-circular indeterminate /></div>

    <v-row v-else density="compact">
      <!-- mode -->
      <v-col cols="12" lg="7">
        <v-card class="h-100" data-test="access-mode">
          <v-card-title class="text-subtitle-1">ログイン方法</v-card-title>
          <v-card-text>
            <p class="text-body-2 mb-3">現在：<v-chip size="small" label color="primary" variant="tonal" data-test="access-current-mode" :data-mode="settings.mode">{{ MODE_LABEL[settings.mode] ?? settings.mode }}</v-chip>
              <span class="text-caption text-medium-emphasis ml-2">あなたは{{ auth.session?.method === 'oidc' ? ' SSO ' : 'パスワード' }}でログイン中</span></p>
            <v-radio-group v-model="selected" hide-details data-test="access-mode-options">
              <div v-for="m in MODES" :key="m.mode" class="mode-opt mb-2" :class="{ current: m.mode === settings.mode }">
                <v-radio :value="m.mode" :disabled="optionOf(m.mode)?.disabled" :data-test="'mode-' + m.mode">
                  <template #label><b>{{ m.title }}</b><v-chip v-if="m.mode === settings.mode" size="x-small" label class="ml-2">現在</v-chip></template>
                </v-radio>
                <div class="text-body-2 pl-10">{{ m.text }}</div>
                <div v-if="optionOf(m.mode)?.reason && m.mode !== settings.mode" class="text-caption text-warning pl-10" :data-test="'mode-reason-' + m.mode">
                  {{ optionOf(m.mode)?.reason }}
                </div>
              </div>
            </v-radio-group>
            <v-btn color="primary" class="mt-2" :disabled="!selected || selected === settings.mode" data-test="access-mode-apply" @click="confirmMode = true">
              変更…
            </v-btn>
            <v-alert type="info" variant="tonal" density="compact" class="mt-4" data-test="access-recovery">
              <div class="text-body-2">SSO が使えなくなったときは、サーバーで次のコマンドを実行すると、パスワードでのログインに戻せます。</div>
              <pre class="cmd mono mt-2">{{ RECOVERY_COMMAND }}</pre>
            </v-alert>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- OIDC -->
      <v-col cols="12" lg="5">
        <v-card class="h-100" data-test="access-oidc">
          <v-card-title class="text-subtitle-1">SSO（OIDC）の設定</v-card-title>
          <v-card-text>
            <dl class="kv">
              <dt>状態</dt>
              <dd><v-chip size="small" label variant="tonal" :color="settings.oidc.configured ? 'success' : 'warning'" data-test="access-oidc-configured">
                {{ settings.oidc.configured ? '設定済み' : '未設定' }}</v-chip></dd>
              <dt>表示名</dt><dd>{{ settings.oidc.label || '—' }}</dd>
              <dt>Issuer</dt><dd class="mono">{{ settings.oidc.issuer || '—' }}</dd>
              <dt>Client ID</dt><dd class="mono">{{ settings.oidc.client_id || '—' }}</dd>
              <dt>Redirect URI</dt><dd class="mono">{{ settings.oidc.redirect_uri || '—' }}</dd>
              <dt>Scopes</dt><dd class="mono">{{ fmtScopes(settings.oidc.scopes) }}</dd>
              <dt>Client secret</dt><dd data-test="access-oidc-secret">{{ settings.oidc.client_secret_set ? '設定済み' : '未設定（public client + PKCE）' }}</dd>
            </dl>
            <div class="text-body-2 mt-3">
              <p class="mb-2">サーバーの環境変数 <span class="mono">WEB_OIDC_*</span> で設定します。</p>
              <p class="mb-0">Entra ID などには、Web Console 用のアプリを MCP 用とは別に登録してください。</p>
            </div>
            <v-divider class="my-3" />
            <div class="text-subtitle-2 mb-1">あなたのアカウントの SSO</div>
            <p class="text-body-2 mb-2" data-test="access-me">
              連携：<b>{{ settings.me.sso_linked ? 'あり' : 'なし' }}</b> ／ SSO でのログイン：<b>{{ settings.me.sso_verified ? '確認済み' : '未確認' }}</b>
            </p>
            <v-btn variant="outlined" :prepend-icon="icons.link" :disabled="!settings.oidc.configured" :loading="linkBusy" data-test="access-link" @click="link">
              このアカウントを SSO と連携
            </v-btn>
            <div v-if="!settings.oidc.configured" class="text-caption text-medium-emphasis mt-1">SSO が設定されていません。</div>
            <div v-else class="text-caption text-medium-emphasis mt-1">SSO のログイン画面に移動します。ログインしたアカウントが {{ auth.session?.user.username }} と連携します。</div>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- users -->
      <v-col cols="12">
        <v-card data-test="access-users">
          <v-card-title class="text-subtitle-1">利用者</v-card-title>
          <v-table density="compact">
            <thead><tr><th>ユーザー名</th><th>役割</th><th>パスワード</th><th>SSO 連携</th><th>状態</th><th>最終ログイン</th><th /></tr></thead>
            <tbody>
              <tr v-for="u in settings.users" :key="u.id" :data-test="'user-row-' + u.username">
                <td>{{ u.username }}<v-chip v-if="u.id === myId" size="x-small" label class="ml-1">あなた</v-chip></td>
                <td>{{ ROLE_LABEL[u.role] ?? u.role }}</td>
                <td>{{ u.has_password ? 'あり' : 'なし' }}</td>
                <td>{{ u.sso_linked ? 'あり' : 'なし' }}</td>
                <td>{{ u.disabled ? '無効' : '有効' }}</td>
                <td class="text-no-wrap">{{ fmtDateTime(u.last_login_at, store.displayTz, false) }}</td>
                <td class="text-end">
                  <v-btn v-if="u.sso_linked" size="small" variant="text" color="warning" :prepend-icon="icons.unlink"
                         :data-test="'unlink-' + u.username" @click="unlinkTarget = u">SSO 連携を解除</v-btn>
                </td>
              </tr>
              <tr v-if="!settings.users.length"><td colspan="7" class="text-medium-emphasis">利用者がいません</td></tr>
            </tbody>
          </v-table>
          <v-card-text class="text-caption text-medium-emphasis">
            利用者の追加とパスワードの再設定は、サーバーのコマンド（<span class="mono">python -m romlogger_web.auth.cli</span>）で行います。
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- mode switch confirmation -->
    <v-dialog v-model="confirmMode" max-width="560" persistent>
      <v-card v-if="settings && selected" data-test="mode-confirm">
        <v-card-title class="text-subtitle-1">ログイン方法を変更しますか？</v-card-title>
        <v-card-text>
          <p class="text-body-2 mb-2">「{{ MODE_LABEL[settings.mode] }}」→「<b>{{ MODE_LABEL[selected] }}</b>」</p>
          <ul class="pl-4 text-body-2">
            <li v-for="l in effect?.lines ?? []" :key="l" class="mb-1">{{ l }}</li>
          </ul>
          <v-alert v-if="effect?.selfLogout" type="warning" variant="tonal" density="compact" class="mt-2" data-test="mode-confirm-self">
            変更すると、あなたはこの画面からログアウトされます。
          </v-alert>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" data-test="mode-confirm-cancel" @click="confirmMode = false">キャンセル</v-btn>
          <v-btn color="warning" variant="flat" :loading="busy" data-test="mode-confirm-ok" @click="applyMode">変更する</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- unlink confirmation -->
    <v-dialog :model-value="!!unlinkTarget" max-width="520" persistent>
      <v-card v-if="unlinkTarget" data-test="unlink-confirm">
        <v-card-title class="text-subtitle-1">SSO との連携を解除しますか？</v-card-title>
        <v-card-text class="text-body-2">
          <p class="mb-2"><b>{{ unlinkTarget.username }}</b> の SSO 連携を解除します。SSO でログイン中の場合はログアウトされます。</p>
          <p v-if="settings?.mode === 'sso_only'" class="mb-2 text-warning">現在は SSO でしかログインできないため、解除するとこの利用者はログインできなくなります。</p>
          <p v-if="unlinkTarget.id === myId && auth.session?.method === 'oidc'" class="mb-0 text-warning">あなた自身の SSO です。解除するとログアウトされます。</p>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" data-test="unlink-cancel" @click="unlinkTarget = null">キャンセル</v-btn>
          <v-btn color="warning" variant="flat" :loading="busy" data-test="unlink-ok" @click="unlink">解除する</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 6px 16px; margin: 0; align-items: center; }
.kv dt { opacity: 0.75; font-size: 0.875rem; }
.kv dd { margin: 0; min-width: 0; word-break: break-all; }
.mode-opt { border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 6px; padding: 4px 10px 8px; }
.mode-opt.current { border-color: rgb(var(--v-theme-primary)); }
.cmd { background: rgba(var(--v-theme-on-surface), 0.06); padding: 6px 10px; border-radius: 6px; white-space: pre-wrap; word-break: break-all; font-size: 0.85rem; margin: 0; }
@media (max-width: 600px) { .kv { grid-template-columns: 1fr; gap: 2px 0; } .kv dd { margin-bottom: 6px; } }
</style>
