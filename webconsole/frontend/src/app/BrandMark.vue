<script setup lang="ts">
// Application icon and name. The icon is the favicon itself (public/favicon.svg), the same
// artwork as the launcher icon of the Android app.
defineProps<{ size?: number }>()
</script>

<template>
  <div class="d-flex align-center ga-3">
    <img src="/favicon.svg" alt="" :width="size ?? 34" :height="size ?? 34">
    <div class="brand-name">RomLogger<small>Web Console</small></div>
  </div>
</template>

<style scoped>
.brand-name { font-size: 1.05rem; font-weight: 800; font-style: italic; line-height: 1.25; }
.brand-name small { display: block; font-size: 0.72rem; font-weight: 400; font-style: normal; opacity: 0.75; }
</style>
