import type { FeatureDef } from '@/app/feature'

// W3: vehicles / devices / pairing codes. Management feature: the menu entry appears
// only when /api/status reports admin === 'ok'; pages opened directly show the reason
// instead of controls when the admin API is disabled or unavailable (AdminGate).
export default {
  id: 'vehicles',
  nav: { to: '/vehicles', title: '車両・端末', icon: 'vehicle', order: 60, group: 'admin' },
  requiresAdmin: true,
  routes: [
    { path: '/vehicles', component: () => import('./pages/VehiclesPage.vue'), meta: { title: '車両・端末' } },
    { path: '/vehicles/devices', component: () => import('./pages/DevicesPage.vue'), meta: { title: '端末' } },
    {
      path: '/vehicles/:vehicleId([0-9a-fA-F-]{36})',
      component: () => import('./pages/VehicleDetailPage.vue'),
      props: true,
      meta: { title: '車両の詳細' },
    },
  ],
} satisfies FeatureDef
