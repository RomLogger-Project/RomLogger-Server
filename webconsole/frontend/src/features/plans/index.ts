import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// Measurement plans (W4, #128): review MCP/Web drafts, approve with the typed content-hash
// prefix, reject / revoke, and queue to a simulated device. Management feature: shown only
// when the admin API is available (requiresAdmin).
export default {
  id: 'plans',
  nav: { to: '/plans', title: tx('plans.measurementPlans'), icon: 'plans', order: 70, group: 'admin' },
  requiresAdmin: true,
  routes: [
    { path: '/plans', component: () => import('./PlansListPage.vue'), meta: { title: tx('plans.measurementPlans') } },
    { path: '/plans/new', component: () => import('./PlanDraftPage.vue'), meta: { title: tx('plans.changeMeasurement2') } },
    { path: '/plans/:id', component: () => import('./PlanDetailPage.vue'), meta: { title: tx('plans.measurementPlanDetails') } },
  ],
} satisfies FeatureDef
