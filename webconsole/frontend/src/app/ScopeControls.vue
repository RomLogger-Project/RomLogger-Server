<script setup lang="ts">
// Vehicle selection. The real/test switch exists only while test data is turned on (情報・設定).
import { computed } from 'vue'
import { store } from '@/shared/store'
import { icons } from '@/shared/icons'

const vehicleItems = computed(() => store.vehicles.map((v) => ({ title: v.display_name, value: v.vehicle_id })))
</script>

<template>
  <v-select v-model="store.vehicleId" :items="vehicleItems" :prepend-inner-icon="icons.vehicle" label="車両"
            density="compact" hide-details variant="outlined" class="scope-vehicle" data-test="vehicle-select" />
  <v-btn-toggle v-if="store.testData" v-model="store.dataClass" mandatory density="compact" variant="outlined" color="primary" class="flex-shrink-0" data-test="data-class">
    <v-btn value="real" size="small" :prepend-icon="icons.real">実測</v-btn>
    <v-btn value="synthetic" size="small" :prepend-icon="icons.synthetic">試験</v-btn>
  </v-btn-toggle>
</template>

<style scoped>
.scope-vehicle { min-width: 0; max-width: 260px; }
</style>
