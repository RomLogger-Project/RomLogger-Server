<script setup lang="ts">
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useDisplay, useTheme } from 'vuetify'
import { useRoute } from 'vue-router'
import { navItems } from './nav'
import UserMenu from './UserMenu.vue'
import BrandMark from './BrandMark.vue'
import ScopeControls from './ScopeControls.vue'
import { bootstrap, canManage, resetData, store } from '@/shared/store'
import { auth, isOwner } from '@/shared/auth'
import { icons } from '@/shared/icons'

const { mdAndUp, smAndUp } = useDisplay()
const route = useRoute()
const drawer = ref<boolean | null>(null)
const theme = useTheme()
watch(() => store.theme, (t) => theme.change(t), { immediate: true })
function cycleTheme() { store.theme = store.theme === 'light' ? 'dark' : store.theme === 'dark' ? 'system' : 'light' }
const themeLabel = computed(() => ({ light: tx('common.light'), dark: tx('common.dark'), system: tx('common.system') })[store.theme])
const contractBad = computed(() => store.status && !store.status.contract.ok)
const nav = computed(() => navItems({ adminOk: store.status?.admin === 'ok', owner: isOwner.value, manages: canManage('any') }))
/** The vehicles are known only after loading, so this is decided here and not in the route guard. */
const notAllowed = computed(() => !!route.meta.manages && !canManage(route.meta.manages))
const GROUP_LABEL = { admin: tx('common.management'), settings: tx('common.settings') } as const
/** Heading shown above the first entry of a menu group. */
const groupHeading = (i: number) => { const g = nav.value[i].group; return g && g !== nav.value[i - 1]?.group ? GROUP_LABEL[g] : null }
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
    <v-navigation-drawer v-model="drawer" :permanent="mdAndUp" width="220" color="nav" class="app-nav">
      <BrandMark class="app-brand px-4" />
      <v-list nav density="comfortable" color="nav-active" bg-color="transparent">
        <template v-for="(n, i) in nav" :key="n.to">
          <v-list-subheader v-if="groupHeading(i)" class="text-caption">{{ groupHeading(i) }}</v-list-subheader>
          <v-list-item :to="n.to" :exact="!!n.exact" :prepend-icon="icons[n.icon]" :title="n.title" :data-test="'nav-' + n.icon" />
        </template>
      </v-list>
    </v-navigation-drawer>

    <v-app-bar density="comfortable" flat color="bar" class="app-bar">
      <v-app-bar-nav-icon v-if="!mdAndUp" :aria-label="tx('common.menu')" @click="drawer = !drawer" />
      <v-app-bar-title class="text-subtitle-1">{{ $route.meta.title }}</v-app-bar-title>
      <div v-if="mdAndUp" class="d-flex align-center ga-2 mr-2 scope-bar"><ScopeControls /></div>
      <v-btn v-if="smAndUp" icon variant="text" :title="tx('common.theme') + themeLabel" :aria-label="tx('common.switchTheme')" @click="cycleTheme"><v-icon :icon="icons.theme" /></v-btn>
      <!-- on phones the theme switch lives in the account menu to keep the bar from overflowing -->
      <UserMenu :theme-label="smAndUp ? null : themeLabel" @cycle-theme="cycleTheme" />
      <!-- narrow screens: the selection gets its own row so that the page title stays readable -->
      <template v-if="!mdAndUp" #extension>
        <div class="d-flex align-center ga-2 px-3 w-100"><ScopeControls /></div>
      </template>
    </v-app-bar>

    <v-main>
      <v-container fluid class="pa-3 pa-md-4">
        <v-alert v-if="store.statusError" type="error" variant="tonal" class="mb-3" data-test="global-error">
          {{ tx('common.cannotGetTheServerStatus', { statusError: store.statusError }) }}
        </v-alert>
        <v-alert v-else-if="contractBad" type="error" variant="tonal" class="mb-3" data-test="contract-error">
          {{ tx('common.theDatabaseDoesNotMatch') }}
        </v-alert>
        <v-alert v-if="store.loaded && !store.vehicles.length && !store.vehiclesError && !contractBad" type="info" variant="tonal" class="mb-3">
          {{ isOwner ? tx('common.thereAreNoVehiclesTo') : tx('common.noVehicleIsShared') }}
        </v-alert>
        <v-alert v-if="store.loaded && notAllowed" type="info" variant="tonal" data-test="view-only">{{ tx('common.viewOnly') }}</v-alert>
        <router-view v-else-if="store.loaded" :key="String(store.vehicleId)" />
        <div v-else class="pa-6"><v-progress-circular indeterminate /></div>
      </v-container>
    </v-main>
    </template>
  </v-app>
</template>

<style>
.scope-bar .scope-vehicle { width: 240px; }
/* Tables scroll sideways when narrow; Japanese words must not collapse into one character per line. */
.v-table th { white-space: nowrap; }
.v-table td { word-break: keep-all; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
</style>
