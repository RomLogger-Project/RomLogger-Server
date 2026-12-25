<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, onMounted, ref } from 'vue'
import { AdminError } from '@/shared/adminClient'
import { ApiError } from '@/shared/api'
import { authApi, type DisplayTz } from '@/shared/authApi'
import { store } from '@/shared/store'
import StateBlock from '@/shared/components/StateBlock.vue'
import { serverApi, type ServerSettings, type ServerValues } from './api'
import { suggestedUrl, timeZones } from './model'

const settings = ref<ServerSettings | null>(null)
const tz = ref<DisplayTz | null>(null)
const url = ref('')
const zone = ref('')
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const busy = ref<string | null>(null)

const text = (e: unknown) => (e instanceof AdminError || e instanceof ApiError ? e.message : tx('common.couldNotSave'))
const locked = (k: keyof ServerValues) => settings.value?.locked.includes(k) ?? false
const zones = computed(() => timeZones(tz.value?.value ?? 'UTC'))

onMounted(async () => {
  try {
    const [s, a] = await Promise.all([serverApi.settings(), authApi.settings()])
    settings.value = s
    tz.value = a.display_tz
    zone.value = a.display_tz.value
    url.value = s.values.public_url || suggestedUrl(window.location.origin)
  } catch (e) { loadError.value = text(e) }
})

async function run(name: string, action: () => Promise<void>) {
  busy.value = name; error.value = null; notice.value = null
  try { await action(); notice.value = tx('common.saved') } catch (e) { error.value = text(e) } finally { busy.value = null }
}
const save = (key: keyof ServerValues, value: string | boolean) => run(key, async () => {
  settings.value = await serverApi.save({ [key]: value })
  if (key === 'public_url') url.value = settings.value.values.public_url
})
const saveZone = () => run('tz', async () => {
  tz.value = (await authApi.saveDisplayTz(zone.value)).display_tz
  store.displayTz = tz.value.value
})
</script>

<template>
  <div data-test="server-page">
    <v-alert v-if="notice" type="success" variant="tonal" density="compact" closable class="mb-3" data-test="server-notice" @click:close="notice = null">{{ notice }}</v-alert>
    <v-alert v-if="error" type="error" variant="tonal" density="compact" closable class="mb-3" data-test="server-error" @click:close="error = null">{{ error }}</v-alert>
    <StateBlock :loading="!settings && !loadError" :error="loadError">
      <v-row v-if="settings && tz" density="compact">
        <v-col cols="12" lg="6">
          <v-card class="h-100">
            <v-card-title class="text-subtitle-1">{{ tx('server_settings.publicUrl') }}</v-card-title>
            <v-card-text>
              <p v-if="!locked('public_url')" class="text-body-2 mb-3">{{ tx('server_settings.publicUrlText') }}</p>
              <v-form @submit.prevent="save('public_url', url.trim())">
                <v-text-field v-model="url" :label="tx('server_settings.publicUrl')" placeholder="https://romlogger.example.com" type="url" inputmode="url" variant="outlined"
                              density="comfortable" :disabled="locked('public_url')" :hint="locked('public_url') ? tx('server_settings.fixed') : ''" persistent-hint data-test="public-url" />
                <v-btn type="submit" color="primary" variant="flat" class="mt-2" :loading="busy === 'public_url'" :disabled="locked('public_url') || url.trim() === settings.values.public_url" data-test="public-url-save">{{ tx('common.save') }}</v-btn>
              </v-form>
            </v-card-text>
          </v-card>
        </v-col>
        <v-col cols="12" lg="6">
          <v-card class="h-100">
            <v-card-title class="text-subtitle-1">{{ tx('server_settings.timeZone') }}</v-card-title>
            <v-card-text>
              <v-autocomplete v-model="zone" :items="zones" :label="tx('server_settings.timeZone')" variant="outlined" density="comfortable" :disabled="tz.locked"
                              :hint="tz.locked ? tx('server_settings.fixed') : tx('server_settings.timeZoneText')" persistent-hint data-test="time-zone" />
              <v-btn color="primary" variant="flat" class="mt-2" :loading="busy === 'tz'" :disabled="tz.locked || !zone || zone === tz.value" data-test="time-zone-save" @click="saveZone">{{ tx('common.save') }}</v-btn>
            </v-card-text>
          </v-card>
        </v-col>
        <v-col cols="12">
          <v-card>
            <v-card-title class="text-subtitle-1">{{ tx('server_settings.devices') }}</v-card-title>
            <v-card-text>
              <v-switch :model-value="settings.values.plan_delivery" color="primary" density="compact" hide-details :label="tx('server_settings.remoteChanges')"
                        :disabled="locked('plan_delivery')" :loading="busy === 'plan_delivery'" data-test="remote-changes" @update:model-value="save('plan_delivery', !!$event)" />
              <p class="text-body-2 text-medium-emphasis mb-3">{{ locked('plan_delivery') ? tx('server_settings.fixed') : tx('server_settings.remoteChangesText') }}</p>
              <v-switch :model-value="settings.values.announce_gzip" color="primary" density="compact" hide-details :label="tx('server_settings.compress')"
                        :disabled="locked('announce_gzip')" :loading="busy === 'announce_gzip'" data-test="compress" @update:model-value="save('announce_gzip', !!$event)" />
              <p class="text-body-2 text-medium-emphasis mb-0">{{ locked('announce_gzip') ? tx('server_settings.fixed') : tx('server_settings.compressText') }}</p>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>
    </StateBlock>
  </div>
</template>
