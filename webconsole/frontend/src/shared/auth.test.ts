import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  auth, clearAuth, csrfHeaderFor, isPreLoginPost, isSessionExpiry, noteResponse, onSessionExpired, postHeaders,
  safeRedirect, setSession, type Session,
} from './auth'

const session = (csrf = 'tok-abc'): Session => ({
  user: { id: 'u1', username: 'alice', role: 'owner' }, method: 'local', mode: 'local',
  expires_at: '2026-12-21T12:00:00Z', idle_expires_at: '2026-12-21T02:00:00Z', csrf_token: csrf,
})
afterEach(() => { clearAuth(); onSessionExpired(null) })

describe('safeRedirect (no open redirect)', () => {
  it('keeps same-app relative paths with query and hash', () => {
    expect(safeRedirect('/plans')).toBe('/plans')
    expect(safeRedirect('/analysis?params=P8&run=1#x')).toBe('/analysis?params=P8&run=1#x')
    expect(safeRedirect(['/trips', '/x'])).toBe('/trips')
  })
  it.each([
    '//evil.example/x', '/\\evil.example', '\\\\evil.example', 'https://evil.example/', 'http:/evil', 'javascript:alert(1)',
    'evil.example', '', ' /plans', '/\t/evil.example', '/\n/evil', '/login', '/login?redirect=/x', '/api/vehicles', '/api',
    '/%5Cevil', undefined, null, 42, {}, '/' + 'a'.repeat(3000),
  ])('rejects %j', (raw) => {
    const r = safeRedirect(raw)
    if (raw === '/%5Cevil') expect(r.startsWith('/') && !r.startsWith('//')).toBe(true) // stays a local path
    else expect(r).toBe('/')
  })
})

describe('CSRF header selection', () => {
  it('pre-login POSTs send "1" only without a session', () => {
    expect(isPreLoginPost('/api/auth/login')).toBe(true)
    expect(isPreLoginPost('/api/auth/oidc/start', { purpose: 'login' })).toBe(true)
    expect(isPreLoginPost('/api/auth/oidc/start', { purpose: 'link' })).toBe(false)
    expect(csrfHeaderFor('/api/auth/login', {}, null)).toBe('1')
    expect(csrfHeaderFor('/api/auth/oidc/start', { purpose: 'login' }, null)).toBe('1')
  })
  it('authenticated POSTs need the session token and never fall back to "1"', () => {
    expect(csrfHeaderFor('/api/admin/vehicles', {}, null)).toBeNull()
    expect(csrfHeaderFor('/api/auth/oidc/start', { purpose: 'link' }, null)).toBeNull()
    expect(csrfHeaderFor('/api/auth/logout', {}, null)).toBeNull()
    expect(postHeaders('/api/auth/settings/mode', { mode: 'local' })).toBeNull()
    setSession(session('tok-xyz'))
    expect(postHeaders('/api/admin/plans')).toEqual({ Accept: 'application/json', 'Content-Type': 'application/json', 'X-RomLogger-CSRF': 'tok-xyz' })
  })
})

describe('401 handling', () => {
  it('classifies 401s', () => {
    expect(isSessionExpiry(401, '/api/status')).toBe(true)
    expect(isSessionExpiry(401, '/api/admin/plans?x=1', 'unauthenticated')).toBe(true)
    expect(isSessionExpiry(401, '/api/vehicles/x/series')).toBe(true)
    expect(isSessionExpiry(403, '/api/admin/plans', 'forbidden')).toBe(false)
    expect(isSessionExpiry(401, '/api/auth/login', 'invalid_credentials')).toBe(false)
    expect(isSessionExpiry(401, '/api/auth/session', 'unauthenticated')).toBe(false)
    expect(isSessionExpiry(401, '/api/auth/config')).toBe(false)
    expect(isSessionExpiry(401, '/api/auth/password', 'invalid_credentials')).toBe(false)
    expect(isSessionExpiry(401, '/api/auth/password', 'unauthenticated')).toBe(true)
  })
  it('clears the in-memory session and calls the expiry handler', () => {
    const h = vi.fn()
    onSessionExpired(h)
    setSession(session())
    expect(noteResponse(500, '/api/status')).toBe(false)
    expect(auth.session).not.toBeNull()
    expect(noteResponse(401, '/api/status', 'unauthenticated')).toBe(true)
    expect(auth.session).toBeNull()
    expect(h).toHaveBeenCalledTimes(1)
  })
})
