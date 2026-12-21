import { FEATURES } from './features'
import type { FeatureDef } from './feature'

export type NavItem = NonNullable<FeatureDef['nav']> & { requiresAdmin: boolean; requiresOwner: boolean }

export interface NavContext {
  /** /api/status admin === 'ok' */
  adminOk: boolean
  /** logged-in user's role is owner */
  owner: boolean
}

/** Whether the logged-in user may see a feature (UI only: the server enforces roles). */
export function canSee(f: FeatureDef, ctx: NavContext): boolean {
  if (f.public) return false
  if (f.requiresAdmin && !(ctx.owner && ctx.adminOk)) return false
  if (f.requiresOwner && !ctx.owner) return false
  return true
}

/** Menu entries: management features only for owners while the admin API is available. */
export function navItems(ctx: NavContext, features: FeatureDef[] = FEATURES): NavItem[] {
  return features
    .filter((f) => f.nav && canSee(f, ctx))
    .map((f) => ({ ...f.nav!, requiresAdmin: !!f.requiresAdmin, requiresOwner: !!f.requiresOwner }))
    .sort((a, b) => a.order - b.order)
}
