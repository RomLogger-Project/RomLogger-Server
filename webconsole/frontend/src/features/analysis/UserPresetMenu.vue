<script setup lang="ts">
// Saved analysis presets (browser localStorage only; nothing is sent to the server).
import { ref } from 'vue'
import { deletePreset, loadPresets, PresetError, savePreset, MAX_NAME, type UserPreset } from './userPresets'

const props = defineProps<{ current: Omit<UserPreset, 'id' | 'created_at' | 'name'> }>()
const emit = defineEmits<{ apply: [UserPreset] }>()

const list = ref<UserPreset[]>(loadPresets())
const dialog = ref(false)
const name = ref('')
const err = ref<string | null>(null)
function open() { list.value = loadPresets(); name.value = ''; err.value = null; dialog.value = true }
function doSave() {
  try { list.value = savePreset({ ...props.current, name: name.value }); dialog.value = false } catch (e) {
    err.value = e instanceof PresetError ? e.message : '保存できませんでした'
  }
}
function remove(id: string) { list.value = deletePreset(id) }
const summary = (p: UserPreset) => [p.parameter_ids.join(', '), p.x && p.y ? `散布図 ${p.x}×${p.y}` : '', p.tolerance_ms !== undefined ? `許容差 ${p.tolerance_ms} ms` : ''].filter(Boolean).join(' ・ ')
</script>

<template>
  <div class="d-inline-flex ga-2">
    <v-menu location="bottom start" @update:model-value="(o: boolean) => o && (list = loadPresets())">
      <template #activator="{ props: ap }">
        <v-btn v-bind="ap" size="small" variant="tonal" data-test="user-presets">保存したプリセット（{{ list.length }}）</v-btn>
      </template>
      <v-list density="compact" max-width="420" data-test="user-preset-list">
        <v-list-item v-if="!list.length" title="保存したプリセットはありません" subtitle="このブラウザーにだけ保存されます" />
        <v-list-item v-for="p in list" :key="p.id" :title="p.name" :subtitle="summary(p)" data-test="user-preset-item" @click="emit('apply', p)">
          <template #append>
            <v-btn size="x-small" variant="text" color="error" :data-test="'user-preset-delete'" @click.stop="remove(p.id)">削除</v-btn>
          </template>
        </v-list-item>
      </v-list>
    </v-menu>
    <v-btn size="small" variant="tonal" :disabled="!current.parameter_ids.length && !current.x" data-test="user-preset-save" @click="open">現在の項目を保存</v-btn>
    <v-dialog v-model="dialog" max-width="420">
      <v-card title="プリセットを保存">
        <v-card-text>
          <v-text-field v-model="name" label="名前" :counter="MAX_NAME" :error-messages="err ?? undefined" autofocus data-test="user-preset-name" @keyup.enter="doSave" />
          <div class="text-caption text-medium-emphasis">{{ summary({ ...current, id: '', name: '', created_at: '' }) }}</div>
          <div class="text-caption text-medium-emphasis mt-1">項目の選択だけをこのブラウザー（localStorage）に保存します。データやサーバーには保存しません。同じ名前は上書きします。</div>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn @click="dialog = false">キャンセル</v-btn>
          <v-btn color="primary" data-test="user-preset-confirm" @click="doSave">保存</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>
