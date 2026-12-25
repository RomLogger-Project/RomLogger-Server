import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

export default {
  id: 'dashboard',
  nav: { to: '/', title: tx('dashboard.dashboard'), icon: 'dashboard', order: 10, exact: true },
  routes: [{ path: '/', component: () => import('./DashboardPage.vue'), meta: { title: tx('dashboard.dashboard') } }],
} satisfies FeatureDef
