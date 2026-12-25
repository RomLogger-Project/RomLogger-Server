import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// Nested under one parent route so the 解析 menu entry stays active on every view;
// AnalysisLayout renders the sub-navigation. Add a view = one child route here.
export default {
  id: 'analysis',
  nav: { to: '/analysis', title: tx('common.analysis'), icon: 'analysis', order: 30 },
  routes: [{
    path: '/analysis', component: () => import('./AnalysisLayout.vue'),
    children: [
      // Links made before the check view existed point here with the parameters of a chart.
      { path: '', component: () => import('./CheckPage.vue'), meta: { title: tx('common.analysis') },
        beforeEnter: (to) => (['params', 'preset', 'from'].some((k) => to.query[k]) ? { path: '/analysis/series', query: to.query } : true) },
      { path: 'series', component: () => import('./AnalysisPage.vue'), meta: { title: tx('analysis.analysisSeries') } },
      { path: 'compare', component: () => import('./ComparePage.vue'), meta: { title: tx('analysis.analysisCompare') } },
      { path: 'distribution', component: () => import('./DistributionPage.vue'), meta: { title: tx('analysis.analysisDistribution') } },
      { path: 'quality', component: () => import('./QualityPage.vue'), meta: { title: tx('analysis.analysisDataQuality') } },
    ],
  }],
} satisfies FeatureDef
