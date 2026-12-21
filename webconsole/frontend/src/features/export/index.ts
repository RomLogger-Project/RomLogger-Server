import type { FeatureDef } from '@/app/feature'

export default {
  id: 'export',
  nav: { to: '/export', title: 'エクスポート', icon: 'export', order: 50 },
  routes: [{ path: '/export', component: () => import('./ExportPage.vue'), meta: { title: 'エクスポート' } }],
} satisfies FeatureDef
