import { createRouter, createWebHistory } from 'vue-router'

export const NAV = [
  { to: '/', title: 'ダッシュボード', icon: 'dashboard' },
  { to: '/calendar', title: 'ログカレンダー', icon: 'calendar' },
  { to: '/analysis', title: '解析', icon: 'analysis' },
  { to: '/trips', title: '走行履歴', icon: 'trips' },
  { to: '/export', title: 'エクスポート', icon: 'export' },
  { to: '/info', title: '情報・設定', icon: 'info' },
] as const

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('./pages/DashboardPage.vue'), meta: { title: 'ダッシュボード' } },
    { path: '/calendar', component: () => import('./pages/CalendarPage.vue'), meta: { title: 'ログカレンダー' } },
    { path: '/runs/:runId', component: () => import('./pages/RunDetailPage.vue'), meta: { title: 'run 詳細' } },
    { path: '/analysis', component: () => import('./pages/AnalysisPage.vue'), meta: { title: '解析' } },
    { path: '/trips', component: () => import('./pages/TripsPage.vue'), meta: { title: '走行履歴' } },
    { path: '/export', component: () => import('./pages/ExportPage.vue'), meta: { title: 'エクスポート' } },
    { path: '/info', component: () => import('./pages/InfoPage.vue'), meta: { title: '情報・設定' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
router.afterEach((to) => { document.title = `${String(to.meta.title ?? '')} | RomLogger Web Console` })
