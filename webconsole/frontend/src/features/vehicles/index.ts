import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// W3: vehicles / devices / pairing codes. Management feature: the menu entry appears
// only when /api/status reports admin === 'ok'; pages opened directly show the reason
// instead of controls when the admin API is disabled or unavailable (AdminGate).
export default {
  id: 'vehicles',
  nav: { to: '/vehicles', title: tx('common.vehiclesDevices'), icon: 'vehicle', order: 60, group: 'admin' },
  requiresAdmin: true,
  routes: [
    { path: '/vehicles', component: () => import('./pages/VehiclesPage.vue'), meta: { title: tx('common.vehiclesDevices') } },
    { path: '/vehicles/devices', component: () => import('./pages/DevicesPage.vue'), meta: { title: tx('common.device') } },
    {
      path: '/vehicles/:vehicleId([0-9a-fA-F-]{36})',
      component: () => import('./pages/VehicleDetailPage.vue'),
      props: true,
      meta: { title: tx('vehicles.vehicleDetails') },
    },
  ],
} satisfies FeatureDef
