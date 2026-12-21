import type { FeatureDef } from '@/app/feature'

export default {
  id: 'trips',
  nav: { to: '/trips', title: '走行履歴', icon: 'trips', order: 40 },
  routes: [{ path: '/trips', component: () => import('./TripsPage.vue'), meta: { title: '走行履歴' } }],
} satisfies FeatureDef
