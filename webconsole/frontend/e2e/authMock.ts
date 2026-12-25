// In-browser stand-in for the W6 auth API (docs/interfaces/web_auth_v1.md §4) plus minimal
// synthetic read endpoints, so auth.spec.ts runs without any backend: it intercepts every
// /api/* request. Session = in-mock state (the real one is an HttpOnly cookie). Values are fictional.
import type { Page, Route } from '@playwright/test'

type Mode = 'local' | 'hybrid' | 'sso_only'
export interface MockUser { id: string; username: string; password: string | null; role: 'owner' | 'viewer'; sso_linked?: boolean }
export interface AuthMockOptions {
  mode?: Mode
  ssoAvailable?: boolean
  setupRequired?: boolean
  /** the first user can be created on the login page */
  browserSetup?: boolean
  /** SSO is set with environment variables */
  oidcLocked?: boolean
  users?: MockUser[]
  /** start already logged in as this user (e.g. via SSO) */
  loggedInAs?: { username: string; method: 'local' | 'oidc' }
  ssoVerified?: boolean
  admin?: 'ok' | 'disabled' | 'unavailable'
  /** what a user who is not an owner may do with the vehicle (null: nothing is shared) */
  access?: { role: 'viewer' | 'manager'; show_position: boolean } | null
}

export const OWNER: MockUser = { id: 'u-owner', username: 'owner1', password: 'correct-horse-battery', role: 'owner', sso_linked: true }
export const VIEWER: MockUser = { id: 'u-viewer', username: 'viewer1', password: 'viewer-password-1', role: 'viewer' }
export const VEHICLE = { vehicle_id: '00000000-0000-4000-8000-0000000000a1', display_name: '合成車両（架空・認証試験）', created_at: null, devices: [] }

export async function installAuthMock(page: Page, opts: AuthMockOptions = {}) {
  const users = opts.users ?? [OWNER, VIEWER]
  const state = {
    mode: opts.mode ?? 'local' as Mode,
    session: null as null | { user: MockUser; method: 'local' | 'oidc'; csrf: string },
    posts: [] as { path: string; body: any; csrf: string | undefined; contentType: string | undefined }[],
    csrfViolations: [] as string[],
    dataBeforeLogin: [] as string[],
    seq: 0,
  }
  const newSession = (user: MockUser, method: 'local' | 'oidc') => { state.seq += 1; state.session = { user, method, csrf: `csrf-${state.seq}-${user.id}` } }
  if (opts.loggedInAs) newSession(users.find((u) => u.username === opts.loggedInAs!.username)!, opts.loggedInAs.method)

  const json = (route: Route, status: number, body?: unknown) =>
    route.fulfill({ status, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body: body === undefined ? '' : JSON.stringify(body) })
  const err = (route: Route, status: number, code: string) => json(route, status, { error: { code, message: code } })
  const sessionBody = () => ({
    user: { id: state.session!.user.id, username: state.session!.user.username, role: state.session!.user.role },
    method: state.session!.method, mode: state.mode,
    expires_at: new Date(Date.now() + 12 * 3600e3).toISOString(), idle_expires_at: new Date(Date.now() + 2 * 3600e3).toISOString(),
    csrf_token: state.session!.csrf,
  })
  const settingsBody = () => ({
    mode: state.mode,
    oidc: { configured: opts.ssoAvailable !== false, issuer: 'https://idp.example.test/tenant', client_id: 'web-console-client', redirect_uri: 'https://console.example.test/api/auth/oidc/callback', scopes: 'openid profile', client_secret_set: true, label: 'Example SSO', locked: opts.oidcLocked !== false },
    display_tz: { value: 'Asia/Tokyo', locked: false },
    users: users.map((u) => ({ id: u.id, username: u.username, role: u.role, has_password: !!u.password, sso_linked: !!u.sso_linked, disabled: false, last_login_at: '2026-12-20T01:02:03Z' })),
    me: { sso_linked: !!state.session?.user.sso_linked, sso_verified: !!opts.ssoVerified },
  })

  // fallback: synthetic read API; 401 without a session (like the real server)
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (!state.session) { state.dataBeforeLogin.push(url.pathname); return err(route, 401, 'unauthenticated') }
    const p = url.pathname
    if (p === '/api/status') {
      return json(route, 200, {
        version: '0.0.0-test', display_tz: 'Asia/Tokyo', contract: { ok: true, code: 'ok', schema_version: 'test', problems: [] },
        verified_schema_versions: ['test'], access_jwt_verification: false, limits: {}, map_tiles: { default: 'off', provider_origin: 'https://tile.example.test' },
        admin: opts.admin ?? 'ok',
      })
    }
    if (p === '/api/vehicles') {
      const access = state.session.user.role === 'owner' ? { role: 'owner', show_position: true } : opts.access === undefined ? { role: 'viewer', show_position: false } : opts.access
      return json(route, 200, { items: access ? [{ ...VEHICLE, access }] : [] })
    }
    if (p.endsWith('/overview')) {
      return json(route, 200, { vehicle_id: VEHICLE.vehicle_id, latest: [], latest_other_class_window_days: 7, runs: 0, counts_scope_runs: 0, real_observations: 0, synthetic_observations: 0, gap_records: 0, event_records: 0, first_captured_at: null, table_row_estimates: {}, parameters: [], recent_runs: [] })
    }
    return err(route, 404, 'not_found')
  })

  await page.route('**/api/auth/**', async (route) => {
    const req = route.request()
    const p = new URL(req.url()).pathname
    if (req.method() === 'GET') {
      if (p === '/api/auth/config') return json(route, 200, { mode: state.mode, local_enabled: state.mode !== 'sso_only', sso: { available: opts.ssoAvailable !== false && state.mode !== 'local', label: 'Example SSO' }, setup_required: !!opts.setupRequired, browser_setup: !!opts.browserSetup })
      if (!state.session) return err(route, 401, 'unauthenticated')
      if (p === '/api/auth/session') return json(route, 200, sessionBody())
      if (p === '/api/auth/settings') return state.session.user.role === 'owner' ? json(route, 200, settingsBody()) : err(route, 403, 'forbidden')
      return err(route, 404, 'not_found')
    }
    // POST: JSON + CSRF (session token, or "1" for pre-login POSTs without a session)
    const body = req.postDataJSON() ?? {}
    const csrf = req.headers()['x-romlogger-csrf']
    const contentType = req.headers()['content-type']
    state.posts.push({ path: p, body, csrf, contentType })
    const preLogin = p === '/api/auth/login' || p === '/api/auth/setup' || (p === '/api/auth/oidc/start' && body.purpose === 'login')
    const expected = state.session ? state.session.csrf : preLogin ? '1' : null
    if (!contentType?.startsWith('application/json')) return err(route, 415, 'unsupported_media_type')
    if (!expected || csrf !== expected) { state.csrfViolations.push(p); return err(route, expected ? 403 : 401, expected ? 'csrf_rejected' : 'unauthenticated') }
    switch (p) {
      case '/api/auth/login': {
        if (state.mode === 'sso_only') return err(route, 403, 'local_disabled')
        const u = users.find((x) => x.username === body.username && x.password && x.password === body.password)
        if (!u) return err(route, 401, 'invalid_credentials')
        newSession(u, 'local')
        return json(route, 200, sessionBody())
      }
      case '/api/auth/setup': {
        if (body.code !== 'ABCDE-FGHJK') return err(route, 403, 'invalid_setup_code')
        const u: MockUser = { id: 'u-first', username: body.username, password: body.password, role: 'owner' }
        users.push(u)
        newSession(u, 'local')
        return json(route, 200, sessionBody())
      }
      case '/api/auth/settings/user-create':
        if (users.some((x) => x.username === body.username)) return err(route, 409, 'username_taken')
        users.push({ id: 'u-' + body.username, username: body.username, password: body.password, role: body.role })
        return json(route, 200, settingsBody())
      case '/api/auth/settings/user-update':
        users.find((x) => x.id === body.user_id)!.role = body.role
        return json(route, 200, settingsBody())
      case '/api/auth/settings/oidc':
        if (!body.issuer.startsWith('https://')) return err(route, 422, 'invalid_issuer')
        return json(route, 200, settingsBody())
      case '/api/auth/oidc/start':
        return json(route, 200, { authorization_url: `https://idp.example.test/authorize?purpose=${body.purpose}&state=s` })
      case '/api/auth/logout':
        state.session = null
        return json(route, 204)
      case '/api/auth/password': {
        if (state.session!.user.password !== body.current_password) return err(route, 401, 'invalid_credentials')
        state.session!.user.password = body.new_password
        newSession(state.session!.user, 'local')
        return json(route, 200, sessionBody())
      }
      case '/api/auth/settings/mode': {
        if (state.session!.user.role !== 'owner') return err(route, 403, 'forbidden')
        if (body.mode === 'sso_only' && !opts.ssoVerified) return err(route, 409, 'sso_not_verified')
        state.mode = body.mode
        const out = settingsBody()
        if ((state.mode === 'sso_only' && state.session!.method === 'local') || (state.mode === 'local' && state.session!.method === 'oidc')) state.session = null
        return json(route, 200, out)
      }
      case '/api/auth/settings/unlink': {
        const u = users.find((x) => x.id === body.user_id)
        if (u) u.sso_linked = false
        return json(route, 200, settingsBody())
      }
    }
    return err(route, 404, 'not_found')
  })

  // keep the browser on the app: the IdP is not reachable in tests
  await page.route('https://idp.example.test/**', (route) => route.fulfill({ status: 200, contentType: 'text/html', body: '<p>mock IdP</p>' }))

  return {
    state,
    /** simulate server-side expiry/revocation */
    expire: () => { state.session = null },
  }
}
