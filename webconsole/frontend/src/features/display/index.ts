import type { FeatureDef } from '@/app/feature'

// What the phone in the car shows (S12, #94): request a display and see the result.
export default {
  id: 'display',
  nav: { to: '/display', title: '車載表示', icon: 'display', order: 75, group: 'admin' },
  requiresAdmin: true,
  routes: [{ path: '/display', component: () => import('./DisplayPage.vue'), meta: { title: '車載表示' } }],
} satisfies FeatureDef
