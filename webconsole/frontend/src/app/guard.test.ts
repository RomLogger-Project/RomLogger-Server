import { describe, expect, it } from 'vitest'
import { guardTarget } from './guard'

const r = (fullPath: string, meta: Record<string, unknown> = {}) => ({ fullPath, meta })
describe('guardTarget', () => {
  it('public routes are always reachable', () => {
    expect(guardTarget(r('/login', { public: true }), { loggedIn: false, owner: false })).toBe(true)
  })
  it('no session → /login with a safe redirect back', () => {
    expect(guardTarget(r('/plans?x=1'), { loggedIn: false, owner: false })).toEqual({ path: '/login', query: { redirect: '/plans?x=1' } })
    expect(guardTarget(r('/'), { loggedIn: false, owner: false })).toEqual({ path: '/login', query: {} })
  })
  it('owner-only routes send viewers to the dashboard', () => {
    expect(guardTarget(r('/settings/access', { requiresOwner: true }), { loggedIn: true, owner: false })).toEqual({ path: '/' })
    expect(guardTarget(r('/settings/access', { requiresOwner: true }), { loggedIn: true, owner: true })).toBe(true)
    expect(guardTarget(r('/analysis'), { loggedIn: true, owner: false })).toBe(true)
  })
})
