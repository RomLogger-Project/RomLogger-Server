import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// Settings of the whole server (public URL, remote changes, time zone). Owner only.
export const server = {
  id: 'server',
  nav: { to: '/settings/server', title: tx('server_settings.server'), icon: 'server', order: 92, group: 'settings' },
  requiresAdmin: true,
  routes: [{ path: '/settings/server', component: () => import('./ServerSettingsPage.vue'), meta: { title: tx('server_settings.server') } }],
} satisfies FeatureDef

// AI applications (MCP): on/off, address, who may use which vehicles.
export const ai = {
  id: 'ai',
  nav: { to: '/settings/ai', title: tx('server_settings.ai'), icon: 'ai', order: 93, group: 'settings' },
  requiresAdmin: true,
  routes: [{ path: '/settings/ai', component: () => import('./AiSettingsPage.vue'), meta: { title: tx('server_settings.ai') } }],
} satisfies FeatureDef
