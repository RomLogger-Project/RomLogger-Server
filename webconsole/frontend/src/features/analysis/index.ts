import type { FeatureDef } from '@/app/feature'

export default {
  id: 'analysis',
  nav: { to: '/analysis', title: '解析', icon: 'analysis', order: 30 },
  routes: [{ path: '/analysis', component: () => import('./AnalysisPage.vue'), meta: { title: '解析' } }],
} satisfies FeatureDef
