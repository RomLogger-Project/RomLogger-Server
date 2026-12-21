import type { FeatureDef } from '@/app/feature'

export default {
  id: 'dashboard',
  nav: { to: '/', title: 'ダッシュボード', icon: 'dashboard', order: 10, exact: true },
  routes: [{ path: '/', component: () => import('./DashboardPage.vue'), meta: { title: 'ダッシュボード' } }],
} satisfies FeatureDef
