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
    <template v-if="admin === 'disabled'">管理機能は無効です（このサーバーでは管理APIが設定されていません）。計測計画の確認・承認はできません。</template>
    <template v-else-if="admin === 'unavailable'">管理APIに到達できません。計測計画の確認・承認は現在できません。閲覧機能はそのまま使えます。</template>
    <template v-else>サーバー状態を取得できないため、管理機能を表示できません。</template>
  </v-alert>
</template>
