// Login state for the Web Console (docs/interfaces/web_auth_v1.md §4).
// Everything here lives in memory only: the session cookie is HttpOnly (the browser sends
// it, JS never sees it) and the CSRF token / user info are never written to localStorage,
// sessionStorage or JS-readable cookies. A reload re-reads GET /api/auth/session.
// Keep this module free of '@/shared/store' / router imports (api clients import it).
import { tx } from '@/shared/i18n'
import { computed, reactive } from 'vue'

export type Role = 'owner' | 'viewer'
export type AuthMethod = 'local' | 'oidc'
export type AuthMode = 'local' | 'hybrid' | 'sso_only'

export interface SessionUser { id: string; username: string; role: Role }
export interface Session {
  user: SessionUser; method: AuthMethod; mode: AuthMode
  expires_at: string; idle_expires_at: string; csrf_token: string
}
export interface AuthConfig {
  mode: AuthMode; local_enabled: boolean
  sso: { available: boolean; label: string }
  setup_required: boolean
  /** the first user is created on the login page with a code from the server log */
  browser_setup: boolean
}

export const auth = reactive({
  session: null as Session | null,
  /** true once GET /api/auth/session has answered (with a session or 401) */
  checked: false,
})

export const isLoggedIn = computed(() => !!auth.session)
export const isOwner = computed(() => auth.session?.user.role === 'owner')

export function csrfToken(): string | null { return auth.session?.csrf_token ?? null }

export function setSession(s: Session): void { auth.session = s; auth.checked = true }
export function clearAuth(): void { auth.session = null; auth.checked = true }

// --- CSRF header selection ---------------------------------------------------------

/** POSTs allowed without a session; they send the fixed value "1" (contract §4.3). */
export function isPreLoginPost(path: string, body?: unknown): boolean {
  const p = path.split('?')[0]
  if (p === '/api/auth/login' || p === '/api/auth/setup') return true
  return p === '/api/auth/oidc/start' && (body as { purpose?: unknown } | null | undefined)?.purpose === 'login'
}

/**
 * Value of X-RomLogger-CSRF for a POST, or null when the request must not be sent
 * (an authenticated endpoint while we hold no session). Never falls back to "1" for
 * endpoints that need a session.
 */
export function csrfHeaderFor(path: string, body: unknown, token: string | null = csrfToken()): string | null {
  if (token) return token
  return isPreLoginPost(path, body) ? '1' : null
}

/** Headers for a JSON POST to /api/*; null = no session for an authenticated endpoint. */
export function postHeaders(path: string, body?: unknown): Record<string, string> | null {
  const csrf = csrfHeaderFor(path, body)
  if (!csrf) return null
  return { Accept: 'application/json', 'Content-Type': 'application/json', 'X-RomLogger-CSRF': csrf }
}

// --- 401 handling ------------------------------------------------------------------

/** Endpoints whose 401 is an expected answer, not an expired session. */
const OWN_401 = new Set(['/api/auth/login', '/api/auth/setup', '/api/auth/session', '/api/auth/config'])

/**
 * Whether a response means "the session is gone": any 401 from /api/* except the
 * endpoints above and a wrong-password answer (invalid_credentials, e.g. password change).
 */
export function isSessionExpiry(status: number, path: string, code?: string | null): boolean {
  if (status !== 401) return false
  const p = path.split('?')[0]
  if (!p.startsWith('/api/')) return false
  if (OWN_401.has(p)) return false
  return code !== 'invalid_credentials'
}

type Handler = () => void
let expiredHandler: Handler | null = null
/** The router registers what to do when the session expires (go to /login?expired=1). */
export function onSessionExpired(h: Handler | null): void { expiredHandler = h }

/** Call for every /api response; returns true when it was a session expiry. */
export function noteResponse(status: number, path: string, code?: string | null): boolean {
  if (!isSessionExpiry(status, path, code)) return false
  sessionExpired()
  return true
}

export function sessionExpired(): void {
  clearAuth()
  expiredHandler?.()
}

// --- redirects ---------------------------------------------------------------------

const SAFE_BASE = 'https://romlogger.invalid'

/**
 * Where to go after login. Only same-app relative paths: must start with a single "/",
 * no "//", no backslash, no control characters, no scheme; /login and /api/* are refused.
 * Anything else becomes "/". (No open redirect.)
 */
export function safeRedirect(raw: unknown): string {
  if (Array.isArray(raw)) raw = raw[0]
  if (typeof raw !== 'string' || !raw || raw.length > 2048) return '/'
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return '/'
  if (/[\u0000-\u001f\u007f]/.test(raw)) return '/'
  let u: URL
  try { u = new URL(raw, SAFE_BASE) } catch { return '/' }
  if (u.origin !== SAFE_BASE) return '/'
  const path = u.pathname
  if (path === '/login' || path.startsWith('/login/') || path === '/api' || path.startsWith('/api/')) return '/'
  return path + u.search + u.hash
}

/** Pages of the server itself (login for an AI application), not of this app. */
export const isServerPage = (path: string): boolean => path.startsWith('/oauth/')

// --- labels ------------------------------------------------------------------------

export const ROLE_LABEL: Record<string, string> = { owner: tx('common.owner'), viewer: tx('common.viewer') }
export const METHOD_LABEL: Record<string, string> = { local: tx('common.password'), oidc: 'SSO' }
export const MODE_LABEL: Record<string, string> = { local: tx('common.passwordOnly'), hybrid: tx('common.passwordAndSso'), sso_only: tx('common.ssoOnly') }
