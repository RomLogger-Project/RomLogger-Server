<script setup lang="ts">
// Issue a one-time pairing code for a vehicle.
// The plain code exists only in this component's memory: it is not put in the URL, the
// store, localStorage or logs, and it is wiped when the dialog closes, when the code
// expires and when the component unmounts (admin_api_v1 §5.1, instruction §3/§6).
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { vehiclesApi, TTL_DEFAULT, type IssuedCode } from '../api'
import { adminErrorMessage, fmtCountdown, secondsLeft, TTL_CHOICES } from '../rules'
import { fmtDateTime } from '@/shared/time'
import { store } from '@/shared/store'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ vehicleId: string; vehicleName: string; hasPending?: boolean }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ issued: [] }>()

const ttl = ref(TTL_DEFAULT)
const busy = ref(false)
const error = ref<string | null>(null)
const issued = shallowRef<IssuedCode | null>(null)
const expired = ref(false)
const left = ref(0)
const copied = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

function stopTimer() { if (timer) { clearInterval(timer); timer = null } }
function wipe() {
  stopTimer()
  issued.value = null
  copied.value = false
}

watch(open, (o) => {
  if (o) { ttl.value = TTL_DEFAULT; error.value = null; expired.value = false; busy.value = false }
  wipe()
})
onBeforeUnmount(wipe)

function tick() {
  if (!issued.value) return
  left.value = secondsLeft(issued.value.expires_at)
  if (left.value === 0) { expired.value = true; wipe() }
}

async function issue() {
  if (busy.value) return
  busy.value = true; error.value = null
  try {
    const r = await vehiclesApi.issueCode(props.vehicleId, ttl.value)
    if (!open.value) return // closed while waiting: do not keep the code
    issued.value = r
    tick()
    timer = setInterval(tick, 1000)
    emit('issued')
  } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
}

async function copy() {
  if (!issued.value) return
  try { await navigator.clipboard.writeText(issued.value.pairing_code); copied.value = true } catch { copied.value = false }
}

const expiresText = computed(() => issued.value ? fmtDateTime(issued.value.expires_at, store.displayTz) : '')
</script>

<template>
  <v-dialog v-model="open" max-width="520" persistent>
    <v-card title="ペアリングコード発行" data-test="issue-dialog">
      <v-card-text>
        <div class="text-body-2 mb-3">車両：<strong>{{ vehicleName }}</strong></div>

        <template v-if="issued">
          <v-alert type="warning" variant="tonal" density="compact" class="mb-3">
            このコードは今だけ表示されます。閉じると二度と表示できません（保存されません）。Android アプリの登録画面で入力してください。
          </v-alert>
          <div class="text-center my-4">
            <div class="mono text-display-small font-weight-bold" style="letter-spacing: 0.15em; user-select: all" data-test="pairing-code" aria-label="ペアリングコード">
              {{ issued.pairing_code_display }}
            </div>
            <div class="text-body-2 mt-2" data-test="pairing-expiry">
              有効期限 {{ expiresText }}（残り <span class="mono">{{ fmtCountdown(left) }}</span>）・1回だけ使えます
            </div>
          </div>
          <div class="d-flex justify-center">
            <v-btn variant="tonal" size="small" data-test="pairing-copy" @click="copy">{{ copied ? 'コピーしました' : 'コードをコピー' }}</v-btn>
          </div>
        </template>

        <template v-else-if="expired">
          <v-alert type="info" variant="tonal" data-test="pairing-expired">
            有効期限が切れたため、コードを消去しました。必要なら新しいコードを発行してください。
          </v-alert>
        </template>

        <template v-else>
          <p class="text-body-2 mb-3">
            一時的なコードを発行します。端末がこのコードを入力すると、この車両の端末として登録されます。
          </p>
          <v-alert v-if="hasPending" type="info" variant="tonal" density="compact" class="mb-3" data-test="pending-replaced">
            この車両には有効な未使用コードがあります。新しく発行すると古いコードは自動で取り消されます。
          </v-alert>
          <v-select v-model="ttl" :items="TTL_CHOICES" label="有効期限" density="comfortable" data-test="ttl-select" />
        </template>

        <ErrorAlert :message="error" @close="error = null" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" data-test="issue-close" @click="open = false">{{ issued ? '閉じる（コードを消去）' : '閉じる' }}</v-btn>
        <v-btn v-if="!issued" color="primary" variant="flat" :loading="busy" data-test="issue-submit" @click="issue">
          {{ expired ? '再発行する' : '発行する' }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
