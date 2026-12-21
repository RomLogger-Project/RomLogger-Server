<script setup lang="ts">
// Shows management controls only when the admin API is reachable. Read features never
// depend on it, so the message says that browsing keeps working.
import { computed } from 'vue'
import { store } from '@/shared/store'

const state = computed(() => store.status?.admin ?? null)
const MESSAGE: Record<string, string> = {
  disabled: '管理機能はこの Web Console で有効になっていません（管理 API 未設定）。閲覧機能はそのまま使えます。',
  unavailable: '管理 API に接続できないため、車両・端末の管理操作を停止しています。閲覧機能はそのまま使えます。',
}
</script>

<template>
  <slot v-if="state === 'ok'" />
  <v-alert v-else-if="store.statusError" type="error" variant="tonal" data-test="admin-gate">
    サーバー状態を取得できないため、管理操作を表示しません。
  </v-alert>
  <v-alert v-else type="warning" variant="tonal" data-test="admin-gate" :data-admin="state ?? 'unknown'">
    {{ MESSAGE[state ?? ''] ?? '管理機能の状態を確認できません。' }}
  </v-alert>
</template>
