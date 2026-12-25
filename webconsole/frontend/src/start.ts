import { createApp } from 'vue'
import App from '@/app/App.vue'
import { router } from '@/app/router'
import { vuetify } from '@/app/vuetify'
import '@fontsource-variable/noto-sans-jp/wght.css'
import '@/app/typography.css'
import '@/app/chrome.css'

// Loaded by main.ts once the texts of the language are there.
// Data is loaded by App.vue only after GET /api/auth/session succeeds (router guard).
createApp(App).use(router).use(vuetify).mount('#app')
