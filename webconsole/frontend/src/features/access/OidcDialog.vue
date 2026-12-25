<script setup lang="ts">
// SSO provider. The saved client secret is never sent to the browser: an empty field keeps it.
import { tx } from '@/shared/i18n'
import { ref, watch } from 'vue'
import { ApiError } from '@/shared/api'
import { authApi, type AuthSettings, type OidcSettings } from '@/shared/authApi'
import { settingsErrorMessage } from './access'

const props = defineProps<{ oidc: OidcSettings }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [AuthSettings] }>()
const redirectUri = window.location.origin + '/api/auth/oidc/callback'
const issuer = ref('')
const clientId = ref('')
const secret = ref('')
const label = ref('')
const busy = ref(false)
const error = ref<string | null>(null)

watch(open, (o) => {
  issuer.value = props.oidc.issuer ?? ''
  clientId.value = props.oidc.client_id ?? ''
  label.value = props.oidc.configured ? props.oidc.label ?? '' : ''
  secret.value = ''
  if (o) error.value = null
})

async function run(action: () => Promise<AuthSettings>) {
  busy.value = true; error.value = null
  try { emit('saved', await action()); open.value = false } catch (e) {
    error.value = e instanceof ApiError ? settingsErrorMessage(e.code, e.message) : settingsErrorMessage('unknown')
  } finally { busy.value = false }
}
const save = () => run(() => authApi.saveOidc({
  issuer: issuer.value.trim(), client_id: clientId.value.trim(), label: label.value.trim(),
  ...(secret.value ? { client_secret: secret.value } : {}),
}))
</script>

<template>
  <v-dialog v-model="open" max-width="600" persistent>
    <v-card data-test="oidc-dialog">
      <v-card-title class="text-subtitle-1">{{ tx('access.ssoOidcSettings') }}</v-card-title>
      <v-card-text>
        <p class="text-body-2 mb-1">{{ tx('access.registerThisRedirectUri') }}</p>
        <pre class="cmd mono mb-4" data-test="oidc-redirect">{{ redirectUri }}</pre>
        <v-form @submit.prevent="save">
          <v-text-field v-model="issuer" label="Issuer" placeholder="https://login.microsoftonline.com/<tenant>/v2.0" variant="outlined" density="compact" autocomplete="off" data-test="oidc-issuer" />
          <v-text-field v-model="clientId" label="Client ID" variant="outlined" density="compact" autocomplete="off" data-test="oidc-client-id" />
          <v-text-field v-model="secret" label="Client secret" type="password" variant="outlined" density="compact" autocomplete="new-password"
                        :hint="oidc.client_secret_set ? tx('access.leaveEmptyToKeep') : tx('access.emptyForPublicClient')" persistent-hint class="mb-2" data-test="oidc-secret" />
          <v-text-field v-model="label" :label="tx('access.buttonName')" placeholder="SSO" maxlength="40" variant="outlined" density="compact" autocomplete="off" data-test="oidc-label" />
          <button type="submit" hidden />
        </v-form>
        <v-alert v-if="error" type="error" variant="tonal" density="compact" data-test="oidc-error">{{ error }}</v-alert>
      </v-card-text>
      <v-card-actions>
        <v-btn v-if="oidc.configured" variant="text" color="warning" :disabled="busy" data-test="oidc-remove" @click="run(authApi.removeOidc)">{{ tx('access.removeSso') }}</v-btn>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" :disabled="!issuer.trim() || !clientId.trim()" data-test="oidc-save" @click="save">{{ tx('common.save') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.cmd { background: rgba(var(--v-theme-on-surface), 0.06); padding: 6px 10px; border-radius: 6px; white-space: pre-wrap; word-break: break-all; font-size: 0.85rem; margin: 0; }
</style>
