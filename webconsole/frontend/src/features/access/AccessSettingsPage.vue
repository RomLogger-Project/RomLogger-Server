<script setup lang="ts">
// /settings/access (owner): login mode, SSO provider (fixed when set with environment
// variables), SSO link for the current account, and users. The server enforces owner +
// CSRF on every call and never returns a secret.
import { tx } from '@/shared/i18n'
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
import OidcDialog from './OidcDialog.vue'
import UserDialog from './UserDialog.vue'
import { MODES, fmtScopes, modeOptions, settingsErrorMessage, switchEffect } from './access'

const route = useRoute()
const settings = ref<AuthSettings | null>(null)
const loadError = ref<string | null>(null)
const actionError = ref<string | null>(null)
const notice = ref<string | null>(route.query.linked === '1' ? tx('access.thisAccountIsNowLinked') : null)

const selected = ref<AuthMode | null>(null)
const confirmMode = ref(false)
const busy = ref(false)
const linkBusy = ref(false)
const oidcOpen = ref(false)
const userOpen = ref(false)
const userTarget = ref<AuthUserRow | null>(null)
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

function saved(s: AuthSettings) { settings.value = s; selected.value = null; notice.value = tx('common.saved') }
function openUser(u: AuthUserRow | null) { userTarget.value = u; userOpen.value = true }

async function applyMode() {
  if (!selected.value || !effect.value) return
  busy.value = true; actionError.value = null
  const selfLogout = effect.value.selfLogout
  try {
    settings.value = await authApi.setMode(selected.value)
    confirmMode.value = false
    if (selfLogout) { await toLogin(); return }
    notice.value = tx('access.loginMethodChangedTo', { method: MODE_LABEL[settings.value.mode] })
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
    notice.value = tx('access.ssoUnlinkedFor', { username: u.username })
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
      <div class="mt-2"><v-btn size="small" variant="outlined" :prepend-icon="icons.refresh" @click="load">{{ tx('common.reload') }}</v-btn></div>
    </v-alert>
    <div v-else-if="!settings" class="pa-6"><v-progress-circular indeterminate /></div>

    <v-row v-else density="compact">
      <!-- mode -->
      <v-col cols="12" lg="7">
        <v-card class="h-100" data-test="access-mode">
          <v-card-title class="text-subtitle-1">{{ tx('access.loginMethod') }}</v-card-title>
          <v-card-text>
            <p class="text-body-2 mb-3">{{ tx('access.current') }}<v-chip size="small" label color="primary" variant="tonal" data-test="access-current-mode" :data-mode="settings.mode">{{ MODE_LABEL[settings.mode] ?? settings.mode }}</v-chip>
              <span class="text-caption text-medium-emphasis ml-2">{{ tx('access.youAreLoggedInWith', { method: auth.session?.method === 'oidc' ? ' SSO ' : tx('access.byPassword') }) }}</span></p>
            <v-radio-group v-model="selected" hide-details data-test="access-mode-options">
              <div v-for="m in MODES" :key="m.mode" class="mode-opt mb-2" :class="{ current: m.mode === settings.mode }">
                <v-radio :value="m.mode" :disabled="optionOf(m.mode)?.disabled" :data-test="'mode-' + m.mode">
                  <template #label><b>{{ m.title }}</b><v-chip v-if="m.mode === settings.mode" size="x-small" label class="ml-2">{{ tx('access.current2') }}</v-chip></template>
                </v-radio>
                <div class="text-body-2 pl-10">{{ m.text }}</div>
                <div v-if="optionOf(m.mode)?.reason && m.mode !== settings.mode" class="text-caption text-warning pl-10" :data-test="'mode-reason-' + m.mode">
                  {{ optionOf(m.mode)?.reason }}
                </div>
              </div>
            </v-radio-group>
            <v-btn color="primary" class="mt-2" :disabled="!selected || selected === settings.mode" data-test="access-mode-apply" @click="confirmMode = true">
              {{ tx('access.change') }}
            </v-btn>
            <v-alert type="info" variant="tonal" density="compact" class="mt-4" data-test="access-recovery">
              <div class="text-body-2">{{ tx('access.ifSsoStopsWorkingRun') }}</div>
              <pre class="cmd mono mt-2">{{ RECOVERY_COMMAND }}</pre>
            </v-alert>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- OIDC -->
      <v-col cols="12" lg="5">
        <v-card class="h-100" data-test="access-oidc">
          <v-card-title class="text-subtitle-1">{{ tx('access.ssoOidcSettings') }}</v-card-title>
          <v-card-text>
            <dl class="kv">
              <dt>{{ tx('common.status') }}</dt>
              <dd><v-chip size="small" label variant="tonal" :color="settings.oidc.configured ? 'success' : 'warning'" data-test="access-oidc-configured">
                {{ settings.oidc.configured ? tx('access.configured') : tx('access.notConfigured') }}</v-chip></dd>
              <dt>{{ tx('common.displayName') }}</dt><dd>{{ settings.oidc.label || '—' }}</dd>
              <dt>Issuer</dt><dd class="mono">{{ settings.oidc.issuer || '—' }}</dd>
              <dt>Client ID</dt><dd class="mono">{{ settings.oidc.client_id || '—' }}</dd>
              <dt>Redirect URI</dt><dd class="mono">{{ settings.oidc.redirect_uri || '—' }}</dd>
              <dt>Scopes</dt><dd class="mono">{{ fmtScopes(settings.oidc.scopes) }}</dd>
              <dt>Client secret</dt><dd data-test="access-oidc-secret">{{ settings.oidc.client_secret_set ? tx('access.configured') : tx('access.notSetPublicClientPkce') }}</dd>
            </dl>
            <div class="text-body-2 mt-3">
              <p v-if="settings.oidc.locked" class="mb-2">{{ tx('access.setWithTheEnvironmentVariables') }} <span class="mono">WEB_OIDC_*</span> {{ tx('access.onTheServer') }}</p>
              <v-btn v-else color="primary" variant="flat" class="mb-2" data-test="oidc-edit" @click="oidcOpen = true">{{ settings.oidc.configured ? tx('access.change') : tx('access.setUpSso') }}</v-btn>
            </div>
            <v-divider class="my-3" />
            <div class="text-subtitle-2 mb-1">{{ tx('access.ssoForYourAccount') }}</div>
            <p class="text-body-2 mb-2" data-test="access-me">
              {{ tx('access.linked') }}<b>{{ settings.me.sso_linked ? tx('common.yes') : tx('common.no') }}</b> {{ tx('access.ssoLogin') }}<b>{{ settings.me.sso_verified ? tx('access.verified') : tx('common.notVerified') }}</b>
            </p>
            <v-btn variant="outlined" :prepend-icon="icons.link" :disabled="!settings.oidc.configured" :loading="linkBusy" data-test="access-link" @click="link">
              {{ tx('access.linkThisAccountToSso') }}
            </v-btn>
            <div v-if="!settings.oidc.configured" class="text-caption text-medium-emphasis mt-1">{{ tx('access.ssoIsNotConfigured') }}</div>
            <div v-else class="text-caption text-medium-emphasis mt-1">{{ tx('access.youWillGoToThe', { username: auth.session?.user.username }) }}</div>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- users -->
      <v-col cols="12">
        <v-card data-test="access-users">
          <v-card-title class="text-subtitle-1 d-flex align-center">{{ tx('access.users') }}<v-spacer />
            <v-btn size="small" color="primary" variant="flat" data-test="user-add" @click="openUser(null)">{{ tx('access.addUser') }}</v-btn></v-card-title>
          <v-table density="compact">
            <thead><tr><th>{{ tx('common.username') }}</th><th>{{ tx('access.role') }}</th><th>{{ tx('common.password') }}</th><th>{{ tx('access.ssoLink') }}</th><th>{{ tx('common.status') }}</th><th>{{ tx('access.lastLogin') }}</th><th /></tr></thead>
            <tbody>
              <tr v-for="u in settings.users" :key="u.id" :data-test="'user-row-' + u.username">
                <td>{{ u.username }}<v-chip v-if="u.id === myId" size="x-small" label class="ml-1">{{ tx('access.you') }}</v-chip></td>
                <td>{{ ROLE_LABEL[u.role] ?? u.role }}</td>
                <td>{{ u.has_password ? tx('common.yes') : tx('common.no') }}</td>
                <td>{{ u.sso_linked ? tx('common.yes') : tx('common.no') }}</td>
                <td>{{ u.disabled ? tx('common.disabled') : tx('common.active') }}</td>
                <td class="text-no-wrap">{{ fmtDateTime(u.last_login_at, store.displayTz, false) }}</td>
                <td class="text-end">
                  <v-btn v-if="u.sso_linked" size="small" variant="text" color="warning" :prepend-icon="icons.unlink"
                         :data-test="'unlink-' + u.username" @click="unlinkTarget = u">{{ tx('access.unlinkSso') }}</v-btn>
                  <v-btn v-if="u.id !== myId" size="small" variant="text" color="primary" :data-test="'user-edit-' + u.username" @click="openUser(u)">{{ tx('common.change') }}</v-btn>
                </td>
              </tr>
              <tr v-if="!settings.users.length"><td colspan="7" class="text-medium-emphasis">{{ tx('access.noUsers') }}</td></tr>
            </tbody>
          </v-table>
        </v-card>
      </v-col>
    </v-row>

    <OidcDialog v-if="settings" v-model="oidcOpen" :oidc="settings.oidc" @saved="saved" />
    <UserDialog v-model="userOpen" :user="userTarget" @saved="saved" />

    <!-- mode switch confirmation -->
    <v-dialog v-model="confirmMode" max-width="560" persistent>
      <v-card v-if="settings && selected" data-test="mode-confirm">
        <v-card-title class="text-subtitle-1">{{ tx('access.changeTheLoginMethod') }}</v-card-title>
        <v-card-text>
          <p class="text-body-2 mb-2">{{ tx('access.joinFrom', { from: MODE_LABEL[settings.mode] }) }}<b>{{ MODE_LABEL[selected] }}</b>{{ tx('access.separator2') }}</p>
          <ul class="pl-4 text-body-2">
            <li v-for="l in effect?.lines ?? []" :key="l" class="mb-1">{{ l }}</li>
          </ul>
          <v-alert v-if="effect?.selfLogout" type="warning" variant="tonal" density="compact" class="mt-2" data-test="mode-confirm-self">
            {{ tx('access.youWillBeLoggedOut') }}
          </v-alert>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" data-test="mode-confirm-cancel" @click="confirmMode = false">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="warning" variant="flat" :loading="busy" data-test="mode-confirm-ok" @click="applyMode">{{ tx('common.change') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- unlink confirmation -->
    <v-dialog :model-value="!!unlinkTarget" max-width="520" persistent>
      <v-card v-if="unlinkTarget" data-test="unlink-confirm">
        <v-card-title class="text-subtitle-1">{{ tx('access.unlinkSso2') }}</v-card-title>
        <v-card-text class="text-body-2">
          <p class="mb-2"><b>{{ unlinkTarget.username }}</b> {{ tx('access.willBeUnlinkedFromSso') }}</p>
          <p v-if="settings?.mode === 'sso_only'" class="mb-2 text-warning">{{ tx('access.onlySsoLoginIsAllowed') }}</p>
          <p v-if="unlinkTarget.id === myId && auth.session?.method === 'oidc'" class="mb-0 text-warning">{{ tx('access.thisIsYourOwnSso') }}</p>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" data-test="unlink-cancel" @click="unlinkTarget = null">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="warning" variant="flat" :loading="busy" data-test="unlink-ok" @click="unlink">{{ tx('access.unlink') }}</v-btn>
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
