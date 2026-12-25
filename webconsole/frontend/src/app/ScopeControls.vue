<script setup lang="ts">
// Vehicle selection.
import { computed } from 'vue'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'

const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
</script>

<template>
  <v-select v-model="store.vehicleId" :items="vehicleItems" :prepend-inner-icon="icons.vehicle" label="車両"
            density="compact" hide-details variant="outlined" class="scope-vehicle" data-test="vehicle-select" />
</template>

<style scoped>
.scope-vehicle { min-width: 0; max-width: 260px; }
</style>
