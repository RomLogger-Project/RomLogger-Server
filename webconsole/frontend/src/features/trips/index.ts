import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

export default {
  id: 'trips',
  nav: { to: '/trips', title: tx('common.trips'), icon: 'trips', order: 40 },
  routes: [{ path: '/trips', component: () => import('./TripsPage.vue'), meta: { title: tx('common.trips') } }],
} satisfies FeatureDef
