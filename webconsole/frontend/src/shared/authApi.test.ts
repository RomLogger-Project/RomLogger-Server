// authApi + read API + admin client against a stubbed fetch: credentials, CSRF, 401.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { auth, clearAuth, onSessionExpired, setSession, type Session } from './auth'
import { authApi, fetchSession, safeAuthorizationUrl } from './authApi'
import { api } from './api'
import { adminPost } from './adminClient'

const S: Session = { user: { id: 'u1', username: 'alice', role: 'owner' }, method: 'local', mode: 'local', expires_at: '', idle_expires_at: '', csrf_token: 'tok-1' }
let calls: { url: string; init: RequestInit }[]
let reply: (url: string) => { status: number; body?: unknown }
const expired = vi.fn()

beforeEach(() => {
  calls = []; expired.mockReset(); onSessionExpired(expired)
  vi.stubGlobal('window', { location: { origin: 'http://127.0.0.1:8091' } })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    const r = reply(url)
    return new Response(r.status === 204 ? null : JSON.stringify(r.body ?? {}), { status: r.status, headers: { 'Content-Type': 'application/json' } })
  })
})
afterEach(() => { vi.unstubAllGlobals(); clearAuth(); onSessionExpired(null) })
const hdr = (i: number) => calls[i].init.headers as Record<string, string>

describe('authApi', () => {
  it('login sends JSON + X-RomLogger-CSRF: 1 same-origin, and a wrong password is not an expiry', async () => {
    reply = () => ({ status: 401, body: { error: { code: 'invalid_credentials', message: 'x' } } })
    await expect(authApi.login('alice', 'pw')).rejects.toMatchObject({ code: 'invalid_credentials' })
    expect(calls[0].init.method).toBe('POST')
    expect(calls[0].init.credentials).toBe('same-origin')
    expect(hdr(0)['X-RomLogger-CSRF']).toBe('1')
    expect(hdr(0)['Content-Type']).toBe('application/json')
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ username: 'alice', password: 'pw' })
    expect(expired).not.toHaveBeenCalled()
  })
  it('fetchSession: 401 → null without expiry; session is returned otherwise', async () => {
    reply = () => ({ status: 401, body: { error: { code: 'unauthenticated', message: '' } } })
    expect(await fetchSession()).toBeNull()
    expect(expired).not.toHaveBeenCalled()
    reply = () => ({ status: 200, body: S })
    expect(await fetchSession()).toEqual(S)
  })
  it('authenticated POSTs carry the session token; without a session nothing is sent', async () => {
    await expect(authApi.setMode('hybrid')).rejects.toMatchObject({ status: 401 })
    expect(calls).toHaveLength(0)
    expect(expired).toHaveBeenCalledTimes(1)
    setSession(S)
    reply = () => ({ status: 200, body: { mode: 'hybrid' } })
    await authApi.setMode('hybrid')
    expect(hdr(0)['X-RomLogger-CSRF']).toBe('tok-1')
    reply = () => ({ status: 204 })
    await authApi.logout()
    expect(hdr(1)['X-RomLogger-CSRF']).toBe('tok-1')
  })
  it('409 sso_not_verified is reported, not treated as an expiry', async () => {
    setSession(S)
    reply = () => ({ status: 409, body: { error: { code: 'sso_not_verified', message: 'm' } } })
    await expect(authApi.setMode('sso_only')).rejects.toMatchObject({ status: 409, code: 'sso_not_verified' })
    expect(auth.session).not.toBeNull()
  })
  it('only follows http(s) authorization URLs', () => {
    expect(safeAuthorizationUrl('https://idp.example/authorize?x=1')).toBe('https://idp.example/authorize?x=1')
    expect(safeAuthorizationUrl('javascript:alert(1)')).toBeNull()
    expect(safeAuthorizationUrl('/relative')).toBeNull()
    expect(safeAuthorizationUrl(undefined)).toBeNull()
  })
})

describe('401 from data / admin APIs', () => {
  it('read API: 401 clears the session and triggers the re-login redirect', async () => {
    setSession(S)
    reply = () => ({ status: 401, body: { error: { code: 'unauthenticated', message: '' } } })
    await expect(api.vehicles()).rejects.toMatchObject({ status: 401 })
    expect(calls[0].init.credentials).toBe('same-origin')
    expect(auth.session).toBeNull()
    expect(expired).toHaveBeenCalledTimes(1)
  })
  it('admin client: token on POST, 401 → expiry, 403 is not', async () => {
    setSession(S)
    reply = () => ({ status: 403, body: { error: { code: 'forbidden', message: '' } } })
    await expect(adminPost('vehicles', { display_name: 'x' })).rejects.toMatchObject({ status: 403 })
    expect(hdr(0)['X-RomLogger-CSRF']).toBe('tok-1')
    expect(expired).not.toHaveBeenCalled()
    reply = () => ({ status: 401, body: { error: { code: 'unauthenticated', message: '' } } })
    await expect(adminPost('vehicles', {})).rejects.toMatchObject({ status: 401 })
    expect(expired).toHaveBeenCalledTimes(1)
    await expect(adminPost('vehicles', {})).rejects.toMatchObject({ code: 'unauthenticated' })
    expect(calls).toHaveLength(2) // no session any more: not sent
  })
})
