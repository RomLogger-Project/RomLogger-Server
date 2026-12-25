import type { FeatureDef } from '@/app/feature'

export default {
  id: 'info',
  nav: { to: '/info', title: '情報・設定', icon: 'info', order: 90, group: 'settings' },
  routes: [{ path: '/info', component: () => import('./InfoPage.vue'), meta: { title: '情報・設定' } }],
} satisfies FeatureDef
