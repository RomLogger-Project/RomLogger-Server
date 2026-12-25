// Typed client for the auth endpoints (docs/interfaces/web_auth_v1.md §4).
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import { ApiError, type ApiErrorBody } from '@/shared/api'
import { noteResponse, postHeaders, sessionExpired, type AuthConfig, type AuthMode, type Role, type Session } from '@/shared/auth'

export interface OidcSettings {
  configured: boolean; issuer: string | null; client_id: string | null; redirect_uri: string | null
  scopes: string | string[] | null; client_secret_set: boolean; label: string | null
  /** set with environment variables: not editable here */
  locked: boolean
}
export interface AuthUserRow {
  id: string; username: string; role: Role; has_password: boolean
  sso_linked: boolean; disabled: boolean; last_login_at: string | null
}
export interface DisplayTz { value: string; locked: boolean }
export interface AuthSettings {
  mode: AuthMode; oidc: OidcSettings; users: AuthUserRow[]; display_tz: DisplayTz
  me: { sso_linked: boolean; sso_verified: boolean }
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  let headers: Record<string, string> = { Accept: 'application/json' }
  if (method === 'POST') {
    const h = postHeaders(path, body)
    if (!h) { sessionExpired(); throw new ApiError(401, 'unauthenticated', tx('common.pleaseLogIn')) }
    headers = h
  }
  let res: Response
  try {
    res = await fetch(path, {
      method, headers, credentials: 'same-origin', cache: 'no-store',
      body: method === 'POST' ? JSON.stringify(body ?? {}) : undefined,
    })
  } catch {
    throw new ApiError(0, 'network', tx('common.cannotConnectToTheServer2'))
  }
  const data = res.status === 204 ? null : await res.json().catch(() => null)
  if (!res.ok) {
    const e = (data as ApiErrorBody | null)?.error
    const code = e?.code ?? 'http_' + res.status
    noteResponse(res.status, path, code)
    throw new ApiError(res.status, code, serverMessage(e?.code, e?.message, res.status))
  }
  return data as T
}

export const authApi = {
  config: () => request<AuthConfig>('GET', '/api/auth/config'),
  session: () => request<Session>('GET', '/api/auth/session'),
  login: (username: string, password: string) => request<Session>('POST', '/api/auth/login', { username, password }),
  setup: (code: string, username: string, password: string) => request<Session>('POST', '/api/auth/setup', { code, username, password }),
  logout: () => request<null>('POST', '/api/auth/logout', {}),
  changePassword: (current_password: string, new_password: string) =>
    request<Session>('POST', '/api/auth/password', { current_password, new_password }),
  oidcStart: (purpose: 'login' | 'link', return_to?: string) =>
    request<{ authorization_url: string }>('POST', '/api/auth/oidc/start', { purpose, ...(return_to ? { return_to } : {}) }),
  settings: () => request<AuthSettings>('GET', '/api/auth/settings'),
  setMode: (mode: AuthMode) => request<AuthSettings>('POST', '/api/auth/settings/mode', { mode }),
  unlink: (user_id: string) => request<AuthSettings>('POST', '/api/auth/settings/unlink', { user_id }),
  saveOidc: (o: { issuer: string; client_id: string; client_secret?: string; label: string }) =>
    request<AuthSettings>('POST', '/api/auth/settings/oidc', o),
  removeOidc: () => request<AuthSettings>('POST', '/api/auth/settings/oidc-remove', {}),
  saveDisplayTz: (display_tz: string) => request<AuthSettings>('POST', '/api/auth/settings/display-tz', { display_tz }),
  createUser: (username: string, role: Role, password: string) =>
    request<AuthSettings>('POST', '/api/auth/settings/user-create', { username, role, password }),
  updateUser: (user_id: string, role: Role, disabled: boolean) =>
    request<AuthSettings>('POST', '/api/auth/settings/user-update', { user_id, role, disabled }),
  resetPassword: (user_id: string, password: string) =>
    request<AuthSettings>('POST', '/api/auth/settings/user-password', { user_id, password }),
}

/**
 * The IdP URL the browser is sent to. Only absolute http(s) URLs are followed (never
 * javascript:/data: etc.); anything else is treated as an SSO failure.
 */
export function safeAuthorizationUrl(raw: unknown): string | null {
  if (typeof raw !== 'string') return null
  try {
    const u = new URL(raw)
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null
  } catch { return null }
}

/** Start an SSO login / link: POST oidc/start then leave the app for the IdP. */
export async function startSso(purpose: 'login' | 'link', returnTo?: string): Promise<void> {
  const r = await authApi.oidcStart(purpose, returnTo && returnTo !== '/' ? returnTo : undefined)
  const url = safeAuthorizationUrl(r.authorization_url)
  if (!url) throw new ApiError(502, 'sso_failed', tx('common.couldNotStartSso'))
  window.location.assign(url)
}

/** GET /api/auth/session: the session, or null when not logged in (401). Other errors throw. */
export async function fetchSession(): Promise<Session | null> {
  try { return await authApi.session() } catch (e) {
    if (e instanceof ApiError && e.status === 401) return null
    throw e
  }
}
