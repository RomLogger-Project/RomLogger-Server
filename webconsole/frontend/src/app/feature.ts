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
   * settings of the server: shown only to owners and only when /api/status reports
   * admin === 'ok'; other users opening the route are sent to the dashboard
   */
  requiresAdmin?: boolean
  /**
   * management of vehicles: shown to owners and to users who manage a vehicle, and only when
   * admin === 'ok'. 'selected' pages work on the vehicle selected in the bar, 'any' pages list
   * every vehicle the user manages.
   */
  manages?: 'any' | 'selected'
  /** owner-only features (menu entry and routes); the server enforces the role too */
  requiresOwner?: boolean
  /** routes reachable without a login session (the login page only) */
  public?: boolean
}
