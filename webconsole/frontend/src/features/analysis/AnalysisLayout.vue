<script setup lang="ts">
import AnalysisTabs from './AnalysisTabs.vue'
</script>

<template>
  <div class="d-flex flex-column ga-2">
    <AnalysisTabs />
    <router-view />
  </div>
</template>
