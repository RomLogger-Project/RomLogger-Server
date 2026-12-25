import type { FeatureDef } from '@/app/feature'

// Measurement plans (W4, #128): review MCP/Web drafts, approve with the typed content-hash
// prefix, reject / revoke, and queue to a simulated device. Management feature: shown only
// when the admin API is available (requiresAdmin).
export default {
  id: 'plans',
  nav: { to: '/plans', title: '計測計画', icon: 'plans', order: 70, group: 'admin' },
  requiresAdmin: true,
  routes: [
    { path: '/plans', component: () => import('./PlansListPage.vue'), meta: { title: '計測計画' } },
    { path: '/plans/new', component: () => import('./PlanDraftPage.vue'), meta: { title: '計測の変更' } },
    { path: '/plans/:id', component: () => import('./PlanDetailPage.vue'), meta: { title: '計測計画の詳細' } },
  ],
} satisfies FeatureDef
