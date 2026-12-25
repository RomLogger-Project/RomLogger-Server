import type { RouteRecordRaw } from 'vue-router'
import type { IconName } from '@/shared/icons'

/**
 * One feature module = one folder under src/features/<id>/ with an index.ts that
 * exports a FeatureDef. To add a screen: create the folder, export the def, and add it
 * to FEATURES in src/app/features.ts (nothing else in the shell changes).
 */
export interface FeatureDef {
  id: string
  /** menu entry (omit for features reached only by links) */
  nav?: { to: string; title: string; icon: IconName; order: number; exact?: boolean; group?: 'admin' | 'settings' }
  routes: RouteRecordRaw[]
  /**
   * management features: shown only to owners and only when /api/status reports
   * admin === 'ok'; viewers opening the route are sent to the dashboard
   */
  requiresAdmin?: boolean
  /** owner-only features (menu entry and routes); the server enforces the role too */
  requiresOwner?: boolean
  /** routes reachable without a login session (the login page only) */
  public?: boolean
}
