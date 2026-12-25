import { describe, expect, it } from 'vitest'
import { navItems } from './nav'
import type { FeatureDef } from './feature'

const f = (id: string, order: number, extra: Partial<FeatureDef> = {}): FeatureDef =>
  ({ id, routes: [], nav: { to: `/${id}`, title: id, icon: 'info', order }, ...extra })

describe('navItems', () => {
  const fs = [f('b', 20), f('admin', 15, { requiresAdmin: true }), f('a', 10), f('vehicles', 60, { manages: 'any' }), f('access', 95, { requiresOwner: true }), f('login', 1, { public: true })]

  it('owner: management features only when the admin API is ok; owner-only always', () => {
    expect(navItems({ adminOk: false, owner: true, manages: true }, fs).map((n) => n.to)).toEqual(['/a', '/b', '/access'])
    expect(navItems({ adminOk: true, owner: true, manages: true }, fs).map((n) => n.to)).toEqual(['/a', '/admin', '/b', '/vehicles', '/access'])
  })
  it('a vehicle manager sees the vehicle pages, not the settings of the server', () => {
    expect(navItems({ adminOk: true, owner: false, manages: true }, fs).map((n) => n.to)).toEqual(['/a', '/b', '/vehicles'])
    expect(navItems({ adminOk: false, owner: false, manages: true }, fs).map((n) => n.to)).toEqual(['/a', '/b'])
  })
  it('viewer never sees management or owner-only menus, even when the admin API is ok', () => {
    expect(navItems({ adminOk: true, owner: false, manages: false }, fs).map((n) => n.to)).toEqual(['/a', '/b'])
    expect(navItems({ adminOk: false, owner: false, manages: false }, fs).map((n) => n.to)).toEqual(['/a', '/b'])
  })
  it('public (login) routes are never menu entries', () => {
    expect(navItems({ adminOk: true, owner: true, manages: true }, fs).some((n) => n.to === '/login')).toBe(false)
  })
  it('registers every read feature in the default menu', () => {
    expect(navItems({ adminOk: false, owner: false, manages: false }).map((n) => n.to)).toEqual(['/', '/calendar', '/analysis', '/trips', '/export', '/info'])
    expect(navItems({ adminOk: true, owner: true, manages: true }).map((n) => n.to))
      .toEqual(['/', '/calendar', '/analysis', '/trips', '/export', '/vehicles', '/plans', '/display', '/info', '/settings/server', '/settings/ai', '/settings/access'])
  })
})
