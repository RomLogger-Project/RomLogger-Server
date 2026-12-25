// Pure logic of the server and AI settings (unit-tested).
import { tx } from '@/shared/i18n'
import type { AuthUserRow } from '@/shared/authApi'
import type { AiAccess, AiAccessList, AiClient, AiRole } from './api'

/** Address to suggest as the public URL: the one in the browser, when others can use it. */
export function suggestedUrl(origin: string): string {
  try {
    const u = new URL(origin)
    return u.protocol === 'https:' || ['localhost', '127.0.0.1'].includes(u.hostname) ? u.origin : ''
  } catch { return '' }
}

export const AI_CLIENTS: { value: AiClient; title: string }[] = [
  { value: 'chatgpt', title: 'ChatGPT' },
  { value: 'claude', title: 'Claude' },
  { value: 'local_apps', title: tx('server_settings.appsOnThisComputer') },
]

export type Permission = 'none' | 'read' | 'change'
export const PERMISSIONS: { value: Permission; title: string; text: string }[] = [
  { value: 'none', title: tx('server_settings.none'), text: tx('server_settings.noneText') },
  { value: 'read', title: tx('server_settings.read'), text: tx('server_settings.readText') },
  { value: 'change', title: tx('server_settings.change'), text: tx('server_settings.changeText') },
]
export const permissionTitle = (p: Permission) => PERMISSIONS.find((x) => x.value === p)!.title

export function permissionOf(a: Pick<AiAccess, 'roles' | 'disabled'> | undefined): Permission {
  if (!a || a.disabled || !a.roles.includes('reader')) return 'none'
  return a.roles.includes('planner') ? 'change' : 'read'
}
export const rolesOf = (p: Permission): AiRole[] => (p === 'none' ? [] : p === 'read' ? ['reader'] : ['reader', 'planner'])

export interface Person {
  subject: string; name: string; external: boolean; accountDisabled: boolean
  permission: Permission; vehicleIds: string[]
}

/** The owners' accounts first (others get AI per vehicle, on the vehicle page), then people of an external login service with access. */
export function people(users: AuthUserRow[], list: AiAccessList): Person[] {
  const bySubject = new Map(list.access.map((a) => [a.subject, a]))
  const own = users.map((u) => {
    const subject = `${list.local_issuer}|${u.id}`
    const a = bySubject.get(subject)
    bySubject.delete(subject)
    return { owner: u.role === 'owner', subject, name: u.username, external: false, accountDisabled: u.disabled, permission: permissionOf(a), vehicleIds: a?.vehicle_ids ?? [] }
  })
  const external = [...bySubject.values()].map((a) => ({
    subject: a.subject, name: a.label || a.subject, external: true, accountDisabled: false,
    permission: permissionOf(a), vehicleIds: a.vehicle_ids,
  }))
  return [...own.filter((p) => p.owner).map(({ owner: _owner, ...p }) => p), ...external]
}

export function timeZones(current: string): string[] {
  const all = Intl.supportedValuesOf('timeZone')
  return [...new Set([current, 'UTC', ...all])].sort()
}
