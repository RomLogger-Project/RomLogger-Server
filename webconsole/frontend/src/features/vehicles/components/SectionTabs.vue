<script setup lang="ts">
// Local navigation between the vehicle and device lists (one menu entry for the feature).
import { tx } from '@/shared/i18n'
</script>
<template>
  <v-tabs density="compact" class="mb-3" color="primary">
    <v-tab to="/vehicles" exact data-test="tab-vehicles">{{ tx('common.vehicle') }}</v-tab>
    <v-tab to="/vehicles/devices" data-test="tab-devices">{{ tx('common.device') }}</v-tab>
  </v-tabs>
</template>
