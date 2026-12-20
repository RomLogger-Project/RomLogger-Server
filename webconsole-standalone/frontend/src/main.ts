import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import { vuetify } from './plugins/vuetify'
import { bootstrap } from './lib/store'

createApp(App).use(router).use(vuetify).mount('#app')
void bootstrap()
