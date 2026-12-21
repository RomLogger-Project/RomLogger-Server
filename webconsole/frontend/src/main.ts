import { createApp } from 'vue'
import App from '@/app/App.vue'
import { router } from '@/app/router'
import { vuetify } from '@/app/vuetify'
import { bootstrap } from '@/shared/store'

createApp(App).use(router).use(vuetify).mount('#app')
void bootstrap()
