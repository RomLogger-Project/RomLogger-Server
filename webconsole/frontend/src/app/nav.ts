import { FEATURES } from './features'
import type { FeatureDef } from './feature'

export type NavItem = NonNullable<FeatureDef['nav']> & { requiresAdmin: boolean }

/** Menu entries; management features only when the admin API is available. */
export function navItems(adminOk: boolean, features: FeatureDef[] = FEATURES): NavItem[] {
  return features
    .filter((f) => f.nav && (!f.requiresAdmin || adminOk))
    .map((f) => ({ ...f.nav!, requiresAdmin: !!f.requiresAdmin }))
    .sort((a, b) => a.order - b.order)
}
