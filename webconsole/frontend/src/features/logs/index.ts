import type { FeatureDef } from '@/app/feature'

export default {
  id: 'logs',
  nav: { to: '/calendar', title: 'ログカレンダー', icon: 'calendar', order: 20 },
  routes: [
    { path: '/calendar', component: () => import('./CalendarPage.vue'), meta: { title: 'ログカレンダー' } },
    { path: '/runs/:runId', component: () => import('./RunDetailPage.vue'), meta: { title: 'run 詳細' } },
  ],
} satisfies FeatureDef
