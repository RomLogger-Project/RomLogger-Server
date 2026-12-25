<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, onMounted, reactive, ref } from 'vue'
import { AdminError } from '@/shared/adminClient'
import { ApiError } from '@/shared/api'
import { authApi, type AuthUserRow } from '@/shared/authApi'
import { store } from '@/shared/store'
import StateBlock from '@/shared/components/StateBlock.vue'
import { serverApi, type AiAccessList, type AiClient, type ServerSettings } from './api'
import { AI_CLIENTS, PERMISSIONS, people, permissionTitle, rolesOf, type Permission, type Person } from './model'

const settings = ref<ServerSettings | null>(null)
const list = ref<AiAccessList | null>(null)
const users = ref<AuthUserRow[]>([])
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const busy = ref(false)
const copied = ref(false)

const text = (e: unknown) => (e instanceof AdminError || e instanceof ApiError ? e.message : tx('common.couldNotSave'))
/** The MCP server is configured with environment variables: only the permissions are edited here. */
const fixed = computed(() => settings.value?.locked.includes('ai_enabled') ?? false)
const mcpUrl = computed(() => settings.value?.values.public_url ? settings.value.values.public_url + '/mcp' : null)
// Then AI users also log in with another service, not with the accounts of this site.
const rows = computed(() => list.value ? people(fixed.value ? [] : users.value, list.value) : [])
const vehicleName = (id: string) => store.vehicles.find((v) => v.vehicle_id === id)?.display_name ?? id.slice(0, 8)
const vehicleItems = computed(() => store.vehicles.map((v) => ({ value: v.vehicle_id, title: v.display_name })))

onMounted(async () => {
  try {
    const [s, a, u] = await Promise.all([serverApi.settings(), serverApi.access(), authApi.settings()])
    settings.value = s; list.value = a; users.value = u.users
  } catch (e) { loadError.value = text(e) }
})

async function save(changes: { ai_enabled?: boolean; ai_clients?: AiClient[] }) {
  busy.value = true; error.value = null; notice.value = null
  try { settings.value = await serverApi.save(changes); notice.value = tx('common.saved') } catch (e) { error.value = text(e) } finally { busy.value = false }
}
async function copy() {
  try { await navigator.clipboard.writeText(mcpUrl.value!); copied.value = true } catch { copied.value = false }
}

const edit = reactive({ open: false, isNew: false, subject: '', name: '', permission: 'read' as Permission, vehicleIds: [] as string[], error: null as string | null })
function openEdit(p: Person | null) {
  // One vehicle: preselect it, because access without a vehicle shows nothing.
  const vehicles = p?.vehicleIds.length ? [...p.vehicleIds] : store.vehicles.length === 1 ? [store.vehicles[0].vehicle_id] : []
  Object.assign(edit, {
    open: true, isNew: !p, subject: p?.subject ?? '', name: p?.name ?? '', error: null,
    permission: !p || p.permission === 'none' ? 'read' : p.permission, vehicleIds: vehicles,
  })
}
async function saveAccess() {
  busy.value = true; edit.error = null
  try {
    const none = edit.permission === 'none'
    list.value = await serverApi.setAccess({
      subject: edit.subject.trim(), ...(edit.name.trim() ? { label: edit.name.trim() } : {}),
      roles: rolesOf(edit.permission), vehicle_ids: none ? [] : edit.vehicleIds,
    })
    edit.open = false
    notice.value = tx('common.saved')
  } catch (e) { edit.error = text(e) } finally { busy.value = false }
}
</script>

<template>
  <div data-test="ai-page">
    <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-3" data-test="ai-notice" @click:close="notice = null">{{ notice }}</v-alert>
    <v-alert v-if="error" type="error" variant="tonal" density="compact" closable class="mb-3" data-test="ai-error" @click:close="error = null">{{ error }}</v-alert>
    <StateBlock :loading="!list && !loadError" :error="loadError">
      <v-card v-if="settings" class="mb-3">
        <v-card-title class="text-subtitle-1">{{ tx('server_settings.connection') }}</v-card-title>
        <v-card-text>
          <v-alert v-if="!mcpUrl" type="warning" variant="tonal" density="compact" data-test="ai-needs-url">
            {{ tx('server_settings.setThePublicUrlFirst') }}
            <div class="mt-2"><v-btn size="small" variant="outlined" to="/settings/server">{{ tx('server_settings.openServerSettings') }}</v-btn></div>
          </v-alert>
          <template v-else>
            <p class="text-body-2 mb-2">{{ tx('server_settings.addThisUrl') }}</p>
            <div class="d-flex align-center flex-wrap ga-2 mb-3">
              <code class="mono url" data-test="mcp-url">{{ mcpUrl }}</code>
              <v-btn size="small" variant="tonal" @click="copy">{{ copied ? tx('vehicles.copied') : tx('server_settings.copy') }}</v-btn>
            </div>
          </template>
          <p v-if="fixed" class="text-body-2 text-medium-emphasis mb-0">{{ tx('server_settings.fixed') }}</p>
          <template v-else>
            <v-switch :model-value="settings.values.ai_enabled" color="primary" density="compact" hide-details :disabled="busy" :label="tx('server_settings.allowAi')"
                      data-test="ai-enabled" @update:model-value="save({ ai_enabled: !!$event })" />
            <div class="text-subtitle-2 mt-3">{{ tx('server_settings.allowedApps') }}</div>
            <div class="d-flex flex-wrap ga-4">
              <v-checkbox v-for="c in AI_CLIENTS" :key="c.value" :model-value="settings.values.ai_clients" :value="c.value" :label="c.title" density="compact" hide-details
                          :disabled="busy || !settings.values.ai_enabled" :data-test="'ai-client-' + c.value" @update:model-value="save({ ai_clients: ($event as AiClient[]) })" />
            </div>
          </template>
        </v-card-text>
      </v-card>

      <v-card>
        <v-card-title class="text-subtitle-1 d-flex align-center">{{ tx('server_settings.permissions') }}<v-spacer />
          <v-btn v-if="fixed" size="small" variant="tonal" data-test="ai-add" @click="openEdit(null)">{{ tx('server_settings.addPerson') }}</v-btn></v-card-title>
        <v-card-text v-if="!fixed" class="text-body-2 pb-0">{{ tx('server_settings.othersPerVehicle') }}</v-card-text>
        <v-table density="compact">
          <thead><tr><th>{{ tx('common.username') }}</th><th>{{ tx('server_settings.permission') }}</th><th>{{ tx('common.vehicle') }}</th><th /></tr></thead>
          <tbody>
            <tr v-for="p in rows" :key="p.subject" :data-test="'ai-person-' + p.name" :data-permission="p.permission">
              <td :title="p.external ? p.subject : undefined">{{ p.name }}
                <v-chip v-if="p.external" size="x-small" label class="ml-1">{{ tx('server_settings.external') }}</v-chip>
                <v-chip v-if="p.accountDisabled" size="x-small" label class="ml-1">{{ tx('common.disabled') }}</v-chip></td>
              <td>{{ permissionTitle(p.permission) }}</td>
              <td>{{ p.permission === 'none' ? '—' : p.vehicleIds.map(vehicleName).join(', ') || tx('common.no') }}</td>
              <td class="text-end"><v-btn size="small" variant="text" color="primary" :data-test="'ai-edit-' + p.name" @click="openEdit(p)">{{ tx('common.change') }}</v-btn></td>
            </tr>
          </tbody>
        </v-table>
      </v-card>
    </StateBlock>

    <v-dialog v-model="edit.open" max-width="520" persistent>
      <v-card data-test="ai-edit">
        <v-card-title class="text-subtitle-1">{{ edit.isNew ? tx('server_settings.addPerson') : tx('server_settings.permissionsOf', { name: edit.name }) }}</v-card-title>
        <v-card-text>
          <template v-if="edit.isNew">
            <v-text-field v-model="edit.name" :label="tx('common.displayName')" variant="outlined" density="compact" maxlength="200" />
            <v-text-field v-model="edit.subject" :label="tx('server_settings.externalId')" :hint="tx('server_settings.externalIdText')" persistent-hint class="mb-3" variant="outlined" density="compact" maxlength="512" data-test="ai-subject" />
          </template>
          <v-radio-group v-model="edit.permission" hide-details class="mb-3">
            <v-radio v-for="p in PERMISSIONS" :key="p.value" :value="p.value" :data-test="'ai-permission-' + p.value">
              <template #label><div><b>{{ p.title }}</b><div class="text-body-2">{{ p.text }}</div></div></template>
            </v-radio>
          </v-radio-group>
          <v-select v-if="edit.permission !== 'none'" v-model="edit.vehicleIds" :items="vehicleItems" multiple chips :label="tx('server_settings.vehicles')" variant="outlined" density="comfortable" hide-details data-test="ai-vehicles" />
          <v-alert v-if="edit.error" type="error" variant="tonal" density="compact" class="mt-3" data-test="ai-edit-error">{{ edit.error }}</v-alert>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" @click="edit.open = false">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" :loading="busy" :disabled="!edit.subject.trim() || (edit.permission !== 'none' && !edit.vehicleIds.length)" data-test="ai-save" @click="saveAccess">{{ tx('common.save') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.url { background: rgba(var(--v-theme-on-surface), 0.06); padding: 6px 10px; border-radius: 6px; word-break: break-all; }
</style>
