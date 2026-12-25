<script setup lang="ts">
// Management screens render only when the admin API is reachable; otherwise they say why
// and offer no operation (the read-only features keep working).
import { computed } from 'vue'
import { store } from '@/shared/store'
const admin = computed(() => store.status?.admin ?? null)
</script>
<template>
  <slot v-if="admin === 'ok'" />
  <v-alert v-else-if="!store.loaded" type="info" variant="tonal" density="compact">読み込み中…</v-alert>
  <v-alert v-else type="warning" variant="tonal" data-test="plans-admin-off">
    <template v-if="admin === 'disabled'">計測や表示の変更は、このサーバーでは無効です。</template>
    <template v-else-if="admin === 'unavailable'">管理用のサーバーに接続できないため、計測や表示の変更は使えません。</template>
    <template v-else>サーバーの状態を取得できません。</template>
  </v-alert>
</template>
