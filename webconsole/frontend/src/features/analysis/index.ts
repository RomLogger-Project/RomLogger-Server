import type { FeatureDef } from '@/app/feature'

// Nested under one parent route so the 解析 menu entry stays active on every view;
// AnalysisLayout renders the sub-navigation. Add a view = one child route here.
export default {
  id: 'analysis',
  nav: { to: '/analysis', title: '解析', icon: 'analysis', order: 30 },
  routes: [{
    path: '/analysis', component: () => import('./AnalysisLayout.vue'),
    children: [
      { path: '', component: () => import('./AnalysisPage.vue'), meta: { title: '解析' } },
      { path: 'compare', component: () => import('./ComparePage.vue'), meta: { title: '解析・比較' } },
      { path: 'distribution', component: () => import('./DistributionPage.vue'), meta: { title: '解析・分布' } },
      { path: 'quality', component: () => import('./QualityPage.vue'), meta: { title: '解析・データ品質' } },
    ],
  }],
} satisfies FeatureDef
