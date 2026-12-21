<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useDisplay, useTheme } from 'vuetify'
import { useRoute } from 'vue-router'
import { navItems } from './nav'
import UserMenu from './UserMenu.vue'
import { bootstrap, resetData, store } from '@/shared/store'
import { auth, isOwner } from '@/shared/auth'
import { icons } from '@/shared/icons'

const { mdAndUp, smAndUp } = useDisplay()
const drawer = ref<boolean | null>(null)
const theme = useTheme()
watch(() => store.theme, (t) => theme.change(t), { immediate: true })
function cycleTheme() { store.theme = store.theme === 'light' ? 'dark' : store.theme === 'dark' ? 'system' : 'light' }
const themeLabel = computed(() => ({ light: 'ライト', dark: 'ダーク', system: 'OS設定' })[store.theme])
const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
const contractBad = computed(() => store.status && !store.status.contract.ok)
const nav = computed(() => navItems({ adminOk: store.status?.admin === 'ok', owner: isOwner.value }))
const route = useRoute()
// Data APIs are called only once a login session exists; a user change reloads them.
watch(() => auth.session?.user.id ?? null, (id, prev) => {
  if (prev && id !== prev) resetData()
  if (id) void bootstrap()
}, { immediate: true })
</script>

<template>
  <v-app>
    <!-- login page: no navigation / app bar -->
    <router-view v-if="route.meta.public" />
    <div v-else-if="!auth.session" class="d-flex justify-center align-center" style="min-height: 100dvh" data-test="auth-checking">
      <v-progress-circular indeterminate />
    </div>
    <template v-else>
    <v-navigation-drawer v-model="drawer" :permanent="mdAndUp" width="220">
      <div class="pa-4 text-subtitle-1 font-weight-bold">RomLogger<br><span class="text-caption">Web Console</span></div>
      <v-divider />
      <v-list nav density="comfortable">
        <v-list-item v-for="n in nav" :key="n.to" :to="n.to" :exact="!!n.exact" :prepend-icon="icons[n.icon]" :title="n.title"
                     :data-test="'nav-' + n.icon" />
      </v-list>
    </v-navigation-drawer>

    <v-app-bar density="comfortable" flat border>
      <v-app-bar-nav-icon v-if="!mdAndUp" aria-label="メニュー" @click="drawer = !drawer" />
      <v-app-bar-title class="text-body-1">{{ $route.meta.title }}</v-app-bar-title>
      <v-select v-model="store.vehicleId" :items="vehicleItems" :prepend-inner-icon="icons.vehicle" label="車両"
                density="compact" hide-details variant="outlined" class="mx-2" :style="{ maxWidth: smAndUp ? '240px' : '130px' }" data-test="vehicle-select" />
      <v-btn-toggle v-model="store.dataClass" mandatory density="compact" variant="outlined" class="mr-2" data-test="data-class">
        <v-btn value="real" size="small" :prepend-icon="icons.real">実測</v-btn>
        <v-btn value="synthetic" size="small" :prepend-icon="icons.synthetic">合成</v-btn>
      </v-btn-toggle>
      <v-btn v-if="smAndUp" icon variant="text" :title="'テーマ: ' + themeLabel" aria-label="テーマ切替" @click="cycleTheme"><v-icon :icon="icons.theme" /></v-btn>
      <!-- on phones the theme switch lives in the account menu to keep the bar from overflowing -->
      <UserMenu :theme-label="smAndUp ? null : themeLabel" @cycle-theme="cycleTheme" />
    </v-app-bar>

    <v-main>
      <v-container fluid class="pa-3 pa-md-4">
        <v-alert v-if="store.statusError" type="error" variant="tonal" class="mb-3" data-test="global-error">
          サーバー状態を取得できません：{{ store.statusError }}
        </v-alert>
        <v-alert v-else-if="contractBad" type="error" variant="tonal" class="mb-3" data-test="contract-error">
          DB読み取り契約を満たしていないため、データ表示を停止しています（fail closed）。詳細は「情報・設定」を確認してください。
        </v-alert>
        <v-alert v-if="store.loaded && !store.vehicles.length && !store.vehiclesError && !contractBad" type="info" variant="tonal" class="mb-3">
          参照できる車両がありません。
        </v-alert>
        <router-view v-if="store.loaded" :key="String(store.vehicleId)" />
        <div v-else class="pa-6"><v-progress-circular indeterminate /></div>
        <div class="text-caption text-medium-emphasis mt-6">
          表示TZ: {{ store.displayTz }}（保存はUTC）／ 表示データ: {{ store.dataClass === 'real' ? '実測' : '合成' }}（実測と合成は混ぜません）
        </div>
      </v-container>
    </v-main>
    </template>
  </v-app>
</template>

<style>
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
</style>
