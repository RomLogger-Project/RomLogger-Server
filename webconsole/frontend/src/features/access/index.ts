import type { FeatureDef } from '@/app/feature'

// W6-D: Web Access settings (login mode, OIDC status, SSO links). Owner only; the server
// enforces the role on /api/auth/settings*. MCP settings/grants are NOT managed here.
export default {
  id: 'access',
  nav: { to: '/settings/access', title: 'アクセス設定', icon: 'access', order: 95, group: 'settings' },
  requiresOwner: true,
  routes: [{ path: '/settings/access', component: () => import('./AccessSettingsPage.vue'), meta: { title: 'アクセス設定' } }],
} satisfies FeatureDef
