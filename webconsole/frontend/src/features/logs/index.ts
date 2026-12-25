import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

export default {
  id: 'logs',
  nav: { to: '/calendar', title: tx('logs.logCalendar'), icon: 'calendar', order: 20 },
  routes: [
    { path: '/calendar', component: () => import('./CalendarPage.vue'), meta: { title: tx('logs.logCalendar') } },
    { path: '/runs/:runId', component: () => import('./RunDetailPage.vue'), meta: { title: tx('logs.recordingDetails') } },
  ],
} satisfies FeatureDef
