<script setup lang="ts">
// Vehicle selection.
import { tx } from '@/shared/i18n'
import { computed } from 'vue'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'

const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
</script>

<template>
  <v-select v-model="store.vehicleId" :items="vehicleItems" :prepend-inner-icon="icons.vehicle" :label="tx('common.vehicle')"
            density="compact" hide-details variant="outlined" class="scope-vehicle" data-test="vehicle-select" />
</template>

<style scoped>
.scope-vehicle { min-width: 0; max-width: 260px; }
</style>
