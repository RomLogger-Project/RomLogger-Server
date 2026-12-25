<script setup lang="ts">
// Share the vehicle with a user, or change what that user may do.
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { api, ApiError, type Share } from '@/shared/api'
import { isOwner } from '@/shared/auth'
import { store } from '@/shared/store'
import { localDate } from '@/shared/time'
import { vehiclesApi } from '../api'
import { adminErrorMessage } from '../rules'
import { expiryOf, type ShareRole } from '../sharing'

const props = defineProps<{ vehicleId: string; share: Share | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [] }>()
const username = ref('')
const role = ref<ShareRole>('viewer')
const position = ref(false)
const ai = ref(false)
const until = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const today = computed(() => localDate(Date.now(), store.displayTz))
const manager = computed(() => role.value === 'manager')

watch(open, (o) => {
  if (!o) return
  const s = props.share
  username.value = s?.username ?? ''
  role.value = s?.role ?? 'viewer'
  position.value = s?.role === 'viewer' && s.show_position
  ai.value = s?.allow_ai ?? false
  until.value = s?.expires_at ? localDate(s.expires_at, store.displayTz) : ''
  error.value = null
})
watch(username, () => { error.value = null })

async function save() {
  if (busy.value || !(props.share || username.value.trim())) return
  busy.value = true; error.value = null
  try {
    const userId = props.share?.user_id ?? (await api.findUser(props.vehicleId, username.value.trim())).user_id
    await vehiclesApi.share(props.vehicleId, {
      user_id: userId, role: role.value, show_position: manager.value || position.value, allow_ai: ai.value,
      expires_at: expiryOf(until.value, store.displayTz),
    })
    emit('saved')
    open.value = false
  } catch (e) { error.value = e instanceof ApiError ? e.message : adminErrorMessage(e) } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="520" persistent>
    <v-card :title="share ? tx('vehicles.shareChange', { name: share.username ?? tx('vehicles.shareUnknownUser') }) : tx('vehicles.shareAdd')" data-test="share-dialog">
      <v-card-text>
        <v-text-field v-if="!share" v-model="username" :label="tx('common.username')" :hint="tx('vehicles.shareUserHint')" persistent-hint class="mb-3" autocapitalize="none" spellcheck="false"
                      autocomplete="off" variant="outlined" density="compact" maxlength="64" data-test="share-username" @keyup.enter="save" />
        <v-radio-group v-model="role" hide-details class="mb-2">
          <v-radio value="viewer" data-test="share-viewer"><template #label><div><b>{{ tx('vehicles.shareViewer') }}</b><div class="text-body-2">{{ tx('vehicles.shareViewerText') }}</div></div></template></v-radio>
          <v-radio v-if="isOwner" value="manager" data-test="share-manager"><template #label><div><b>{{ tx('vehicles.shareManager') }}</b><div class="text-body-2">{{ tx('vehicles.shareManagerText') }}</div></div></template></v-radio>
        </v-radio-group>
        <v-switch v-if="!manager" v-model="position" color="primary" density="compact" :label="tx('vehicles.sharePositionLabel')" :hint="tx('vehicles.sharePositionHint')" persistent-hint data-test="share-position" />
        <v-switch v-model="ai" color="primary" density="compact" hide-details :label="tx('vehicles.shareAiLabel')" data-test="share-ai" />
        <v-text-field v-model="until" type="date" :min="today" clearable :label="tx('vehicles.shareUntilLabel')" :hint="tx('vehicles.shareUntilHint')" persistent-hint class="mt-3" variant="outlined"
                      density="compact" data-test="share-until" @click:clear="until = ''" />
        <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mt-3" data-test="share-error">{{ error }}</v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">{{ tx('common.cancel') }}</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" :disabled="!share && !username.trim()" data-test="share-save" @click="save">{{ tx('common.save') }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
