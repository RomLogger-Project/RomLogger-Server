import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

export default {
  id: 'export',
  nav: { to: '/export', title: tx('export.export'), icon: 'export', order: 50 },
  routes: [{ path: '/export', component: () => import('./ExportPage.vue'), meta: { title: tx('export.export') } }],
} satisfies FeatureDef
