<script setup lang="ts">
// Language of the screens. Choosing one reloads the page (shared/i18n.ts).
import { LANGUAGES, chooseLanguage, chosenLanguage, tx, type Language } from '@/shared/i18n'

const AUTO = 'auto'
const items = [{ value: AUTO, title: tx('info.languageAuto') }, ...Object.entries(LANGUAGES).map(([value, l]) => ({ value, title: l.label }))]
const choose = (v: string) => chooseLanguage(v === AUTO ? null : (v as Language))
</script>

<template>
  <v-select :model-value="chosenLanguage() ?? AUTO" :items="items" :aria-label="tx('info.language')" density="compact" variant="outlined" hide-details
            style="max-width: 240px" data-test="language-select" @update:model-value="choose" />
</template>
