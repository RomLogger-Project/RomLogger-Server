import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

export default {
  id: 'info',
  nav: { to: '/info', title: tx('info.infoSettings'), icon: 'info', order: 90, group: 'settings' },
  routes: [{ path: '/info', component: () => import('./InfoPage.vue'), meta: { title: tx('info.infoSettings') } }],
} satisfies FeatureDef
