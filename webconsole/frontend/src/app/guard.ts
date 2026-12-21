import type { RouteLocationNormalized } from 'vue-router'
import { safeRedirect } from '@/shared/auth'

/** Where a route goes for the current auth state (pure: unit-tested). */
export function guardTarget(to: Pick<RouteLocationNormalized, 'fullPath' | 'meta'>, state: { loggedIn: boolean; owner: boolean }) {
  if (to.meta.public) return true
  if (!state.loggedIn) return { path: '/login', query: to.fullPath && to.fullPath !== '/' ? { redirect: safeRedirect(to.fullPath) } : {} }
  if (to.meta.requiresOwner && !state.owner) return { path: '/' }
  return true
}

