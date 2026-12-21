import { createRouter, createWebHistory } from 'vue-router'
import { FEATURES } from './features'

export const router = createRouter({
  history: createWebHistory(),
  routes: [...FEATURES.flatMap((f) => f.routes), { path: '/:pathMatch(.*)*', redirect: '/' }],
})
router.afterEach((to) => { document.title = `${String(to.meta.title ?? '')} | RomLogger Web Console` })
