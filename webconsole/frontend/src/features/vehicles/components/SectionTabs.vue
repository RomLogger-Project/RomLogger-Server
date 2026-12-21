<script setup lang="ts">
// Local navigation between the vehicle and device lists (one menu entry for the feature).
</script>
<template>
  <v-tabs density="compact" class="mb-3" color="primary">
    <v-tab to="/vehicles" exact data-test="tab-vehicles">車両</v-tab>
    <v-tab to="/vehicles/devices" data-test="tab-devices">端末</v-tab>
  </v-tabs>
</template>
