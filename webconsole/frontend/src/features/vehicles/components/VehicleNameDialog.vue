<script setup lang="ts">
// Create a vehicle or change its display name. The ID is assigned by the server and is
// never typed by the user (W3 requirement).
import { computed, ref, watch } from 'vue'
import { vehiclesApi, type AdminVehicle } from '../api'
import { adminErrorMessage, checkDisplayName, DISPLAY_NAME_MAX } from '../rules'
import ErrorAlert from './ErrorAlert.vue'

const props = defineProps<{ vehicle?: AdminVehicle | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [vehicle: AdminVehicle] }>()

const name = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const touched = ref(false)
const isRename = computed(() => !!props.vehicle)
const check = computed(() => checkDisplayName(name.value))
const unchanged = computed(() => isRename.value && check.value.ok && check.value.value === props.vehicle!.display_name)

watch(open, (o) => {
  if (!o) return
  name.value = props.vehicle?.display_name ?? ''
  error.value = null; touched.value = false; busy.value = false
}, { immediate: true })

async function save() {
  touched.value = true
  const c = check.value
  if (!c.ok || unchanged.value || busy.value) return
  busy.value = true; error.value = null
  try {
    const v = isRename.value ? await vehiclesApi.renameVehicle(props.vehicle!.vehicle_id, c.value) : await vehiclesApi.createVehicle(c.value)
    emit('saved', v)
    open.value = false
  } catch (e) { error.value = adminErrorMessage(e) } finally { busy.value = false }
}
</script>

<template>
  <v-dialog v-model="open" max-width="480" :persistent="busy">
    <v-card :title="isRename ? '表示名を変更' : '車両を登録'" data-test="vehicle-name-dialog">
      <v-card-text>
        <p v-if="isRename" class="text-body-2 mb-3">表示名だけを変更します。車両 ID・作成日時・記録済みのデータは変わりません。</p>
        <p v-else class="text-body-2 mb-3">車両 ID はサーバーが自動で採番します。端末はこのあと「ペアリングコード発行」で登録します。</p>
        <v-text-field v-model="name" label="表示名" :counter="DISPLAY_NAME_MAX" autofocus
                      :error-messages="touched && !check.ok ? [check.message] : []"
                      data-test="vehicle-name-input" @keyup.enter="save" @blur="touched = true" />
        <ErrorAlert :message="error" @close="error = null" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="busy" @click="open = false">キャンセル</v-btn>
        <v-btn color="primary" variant="flat" :loading="busy" :disabled="unchanged" data-test="vehicle-name-save" @click="save">
          {{ isRename ? '変更する' : '登録する' }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
