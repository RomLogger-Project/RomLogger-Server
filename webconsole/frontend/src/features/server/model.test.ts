import { describe, expect, it } from 'vitest'
import type { AuthUserRow } from '@/shared/authApi'
import { people, permissionOf, rolesOf, suggestedUrl, timeZones } from './model'

const user = (id: string, disabled = false, role: 'owner' | 'viewer' = 'owner'): AuthUserRow =>
  ({ id, username: 'name-' + id, role, has_password: true, sso_linked: false, disabled, last_login_at: null })

describe('public URL', () => {
  it('is suggested only when others can use it', () => {
    expect(suggestedUrl('https://car.example')).toBe('https://car.example')
    expect(suggestedUrl('http://localhost:8080')).toBe('http://localhost:8080')
    expect(suggestedUrl('http://192.0.2.5:8080')).toBe('')
    expect(suggestedUrl('bad')).toBe('')
  })
})

describe('AI permissions', () => {
  it('round-trip between the choice and the roles', () => {
    for (const p of ['none', 'read', 'change'] as const) expect(permissionOf({ roles: rolesOf(p), disabled: false })).toBe(p)
    expect(permissionOf({ roles: ['reader'], disabled: true })).toBe('none')
    expect(permissionOf(undefined)).toBe('none')
  })
  it('list every owner, then people of another login service', () => {
    const rows = people([user('a'), user('b', true), user('c', false, 'viewer')], { local_issuer: 'romlogger', access: [
      { subject: 'romlogger|a', label: 'old name', disabled: false, roles: ['reader', 'planner'], vehicle_ids: ['v1'] },
      { subject: 'romlogger|c', label: null, disabled: false, roles: ['reader'], vehicle_ids: ['v1'] },
      { subject: 'https://idp|x', label: null, disabled: false, roles: ['reader'], vehicle_ids: [] },
    ] })
    expect(rows.map((r) => [r.name, r.permission, r.external, r.accountDisabled])).toEqual([
      ['name-a', 'change', false, false], ['name-b', 'none', false, true], ['https://idp|x', 'read', true, false]])
  })
})

it('time zones contain the current one', () => {
  expect(timeZones('Asia/Tokyo')).toContain('Asia/Tokyo')
  expect(timeZones('Etc/Odd')).toContain('Etc/Odd')
})
