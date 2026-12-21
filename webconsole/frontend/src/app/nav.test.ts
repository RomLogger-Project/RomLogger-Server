import { describe, expect, it } from 'vitest'
import { navItems } from './nav'
import type { FeatureDef } from './feature'

const f = (id: string, order: number, requiresAdmin = false): FeatureDef =>
  ({ id, requiresAdmin, routes: [], nav: { to: `/${id}`, title: id, icon: 'info', order } })

describe('navItems', () => {
  it('sorts by order and hides admin features unless the admin API is ok', () => {
    const fs = [f('b', 20), f('admin', 15, true), f('a', 10)]
    expect(navItems(false, fs).map((n) => n.to)).toEqual(['/a', '/b'])
    expect(navItems(true, fs).map((n) => n.to)).toEqual(['/a', '/admin', '/b'])
  })
  it('registers every read feature in the default menu', () => {
    expect(navItems(false).map((n) => n.to)).toEqual(['/', '/calendar', '/analysis', '/trips', '/export', '/info'])
  })
})
