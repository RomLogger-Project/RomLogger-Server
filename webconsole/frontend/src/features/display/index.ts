import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// What the phone in the car shows (S12, #94): request a display and see the result.
export default {
  id: 'display',
  nav: { to: '/display', title: tx('display.inCarDisplay'), icon: 'display', order: 75, group: 'admin' },
  manages: 'selected',
  routes: [{ path: '/display', component: () => import('./DisplayPage.vue'), meta: { title: tx('display.inCarDisplay') } }],
} satisfies FeatureDef
