import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { FEATURES } from './features'
import { guardTarget } from './guard'
import { auth, clearAuth, isOwner, onSessionExpired, safeRedirect, setSession } from '@/shared/auth'
import { fetchSession } from '@/shared/authApi'
import { resetData } from '@/shared/store'

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    /** reachable without a session (login page; no main layout) */
    public?: boolean
    /** owner-only route (management / access settings) */
    requiresOwner?: boolean
    /** management of vehicles: App.vue shows a notice instead of the page without the permission */
    manages?: 'any' | 'selected'
  }
}

// Feature-level flags are copied onto each route so the guard can read them.
const featureRoutes: RouteRecordRaw[] = FEATURES.flatMap((f) => f.routes.map((r) => ({
  ...r,
  meta: { ...r.meta, public: !!f.public, requiresOwner: !!(f.requiresOwner || f.requiresAdmin), manages: f.manages },
}) as RouteRecordRaw))

export const router = createRouter({
  history: createWebHistory(),
  routes: [...featureRoutes, { path: '/:pathMatch(.*)*', redirect: '/' }],
})

let sessionLoad: Promise<void> | null = null
/** GET /api/auth/session once per page load (and again after a logout/expiry). */
export function ensureSession(): Promise<void> {
  if (auth.checked) return Promise.resolve()
  sessionLoad ??= fetchSession()
    .then((s) => { if (s) setSession(s); else clearAuth() })
    .catch(() => { clearAuth() }) // server unreachable: the login page shows the error
    .finally(() => { sessionLoad = null })
  return sessionLoad
}

router.beforeEach(async (to) => {
  if (!to.meta.public) await ensureSession()
  return guardTarget(to, { loggedIn: !!auth.session, owner: isOwner.value })
})
router.afterEach((to) => {
  document.title = `${String(to.meta.title ?? '')} | RomLogger Web Console`
  // The session expired while this navigation was pending (the expiry handler saw the old,
  // possibly public, route): do not leave the user on a spinner, go to the login page.
  if (!to.meta.public && auth.checked && !auth.session) void router.replace(expiredLocation(to.fullPath))
})

function expiredLocation(fullPath: string) {
  const redirect = safeRedirect(fullPath)
  return { path: '/login', query: redirect !== '/' ? { expired: '1', redirect } : { expired: '1' } }
}

/** Leave the app state and show the login page (after logout or a mode switch). */
export async function toLogin(query: Record<string, string> = {}): Promise<void> {
  clearAuth()
  resetData()
  await router.replace({ path: '/login', query })
}

// Any 401 from /api/* (session expired / revoked): forget everything and re-login.
onSessionExpired(() => {
  resetData()
  const cur = router.currentRoute.value
  if (cur.meta.public) return
  void router.replace(expiredLocation(cur.fullPath))
})
